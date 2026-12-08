"""Tests of scripts/feature_reach.py, the reach scan of T-FEAT-04, on planted fixture trees.

Standard library only. Each test writes a small assignment tree into a temporary directory: three services whose
entry modules reach every claimed feature package, a harness and a demo driver that import nothing from src/, and
the files the scan reads beside them. A test then breaks one rule and expects the scan to report it. The Git test
builds a throwaway repository with a fake identity and no global or system configuration, plants sealed paths in it
and checks that they are never read. Nothing reads or writes the repository of the assignment, apart from one test
that reads deploy/build_context.py and the entry modules of the working tree to keep the entry-point list current.

Checks: T-FEAT-04
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import feature_reach  # noqa: E402

import build_release  # noqa: E402

NEEDS_GIT = "git is not on PATH: the Git test reads a throwaway repository"

ENTRY = "every entry point"
HARNESS = "the harness imports 0 src/"
DRIVER = "the demo driver is present"
DEMO = "demonstration flag or a seed"
CASE = "task, sequence or case id"
PARSES = "every scanned Python module parses"
SEALED = "0 sealed paths read"

BASE_TREE: dict[str, str] = {
    "deploy/__init__.py": "",
    "deploy/build_context.py": (
        'IMAGES = ("desk", "gate", "counterparty", "migrate", "tick")\n'
        "SERVICE_PACKAGES = {\n"
        '    "desk": ("src/servicekit", "src/desk"),\n'
        '    "gate": ("src/servicekit", "src/gate"),\n'
        '    "counterparty": ("src/counterparty",),\n'
        "}\n"
        'HELPER_MODULES = {"migrate": "deploy/migrate.py", "tick": "deploy/tick.py"}\n'
    ),
    "deploy/migrate.py": "def main(argv):\n    from desk.embedding import load\n\n    return load(argv)\n",
    "deploy/tick.py": "import json\n\nINTERVAL = json.dumps(60)\n",
    "deploy/stackenv.py": "import re\n\nNAME = re.compile('x')\n",
    "db/memory.sql": (
        "CREATE TABLE memory.unverified_claims (claim_id uuid);\n"
        "CREATE TABLE memory.vendor_facts (fact_id uuid);\n"
        "CREATE TABLE memory.precedents (precedent_id uuid);\n"
        "CREATE TABLE memory.preferences (preference_id uuid);\n"
    ),
    "src/servicekit/__init__.py": "",
    "src/desk/__init__.py": "",
    "src/desk/__main__.py": "from .app import create_app\n\ncreate_app()\n",
    "src/desk/app.py": "from . import graph\n\n\ndef create_app():\n    return graph.build()\n",
    "src/desk/graph.py": (
        "from langgraph.graph import StateGraph\n"
        "\n"
        "from .approvals import nodes as approval_nodes\n"
        "from .memory import recall\n"
        "from .planning import nodes as planning_nodes\n"
        "from .retrieval import search\n"
        "from .vendors import contact\n"
        "\n"
        "\n"
        "def build():\n"
        "    graph = StateGraph(dict)\n"
        "    return graph, approval_nodes, recall, planning_nodes, search, contact\n"
    ),
    "src/desk/planning/__init__.py": "",
    "src/desk/planning/nodes.py": "def plan(state):\n    return [state]\n",
    "src/desk/approvals/__init__.py": "",
    "src/desk/approvals/nodes.py": (
        "from langgraph.types import Command, interrupt\n"
        "\n"
        "\n"
        "def ask(value):\n"
        "    answer = interrupt(value)\n"
        "    return Command(resume=answer)\n"
    ),
    "src/desk/memory/__init__.py": "",
    "src/desk/memory/recall.py": 'READ = "SELECT f.value_integer FROM memory.vendor_facts AS f WHERE f.fact_id = %s"\n',
    "src/desk/retrieval/__init__.py": "",
    "src/desk/retrieval/search.py": 'ORDER = "SELECT c.chunk_id FROM kb.chunks c ORDER BY c.embedding <=> %s"\n',
    "src/desk/vendors/__init__.py": "",
    "src/desk/vendors/contact.py": (
        "def send(text):\n    from a2a.helpers import new_text_part\n\n    return new_text_part(text)\n"
    ),
    "src/desk/embedding/__init__.py": "def load(argv):\n    return argv\n",
    "src/gate/__init__.py": "",
    "src/gate/__main__.py": "from .app import create_app\n\ncreate_app()\n",
    "src/gate/app.py": "from .memory import writes\n\n\ndef create_app():\n    return writes\n",
    "src/gate/memory/__init__.py": "",
    "src/gate/memory/writes.py": 'INSERT = "INSERT INTO memory.vendor_facts (fact_id) VALUES (%s)"\n',
    "src/counterparty/__init__.py": "",
    "src/counterparty/__main__.py": "from .app import create_app\n\ncreate_app()\n",
    "src/counterparty/app.py": (
        "from a2a.server.routes import create_jsonrpc_routes\n"
        "\n"
        "\n"
        "def create_app():\n"
        "    return create_jsonrpc_routes()\n"
    ),
    "evals/__init__.py": "",
    "evals/harness/__init__.py": "",
    "evals/harness/run.py": "import json\n\nfrom evals.harness import web\n\nRESULT = json.dumps(web.NAME)\n",
    "evals/harness/web.py": "import urllib.request\n\nNAME = urllib.request.__name__\n",
    "evals/release/__init__.py": "",
    "evals/release/demo_driver.py": "from evals.harness import web\n\nNAME = web.NAME\n",
    "evals/tasks/dev/dev-001.json": "{}\n",
    "evals/tasks/demo/demo-1.json": "{}\n",
    "evals/sequences/dev/dev-s01.json": "{}\n",
}


def write(root: Path, files: Mapping[str, str | None]) -> None:
    """Write each file below root; None removes it."""
    for relative, text in files.items():
        path = root / relative
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")


def by_name(report: Mapping[str, Any], fragment: str) -> dict[str, Any]:
    matches = [item for item in report["criteria"] if fragment in item["name"]]
    if len(matches) != 1:
        raise AssertionError(f"{len(matches)} criteria match {fragment!r}")
    return dict(matches[0])


class FixtureCase(unittest.TestCase):
    """A fresh copy of the passing fixture tree in a temporary directory."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "assignment4"
        write(self.root, BASE_TREE)

    def scan(self, changes: Mapping[str, str | None] | None = None) -> dict[str, Any]:
        write(self.root, changes or {})
        return feature_reach.check(feature_reach.open_directory_tree(self.root))

    def failed(self, report: Mapping[str, Any]) -> set[str]:
        return {item["name"] for item in report["criteria"] if not item["passed"]}


class PassingTreeTest(FixtureCase):
    def test_every_feature_reachable_passes(self) -> None:
        report = self.scan()
        self.assertEqual(self.failed(report), set())
        self.assertTrue(report["passed"])
        self.assertEqual(report["schema"], "a4-feature-reach/1")
        features = {item["feature"]: item for item in report["features"]}
        self.assertEqual(set(features), {"planning", "approvals", "memory", "a2a", "retrieval"})
        approvals = {part["part"]: part["call_sites"] for part in features["approvals"]["parts"]}
        self.assertEqual([site["path"] for site in approvals["interrupt"]], ["src/desk/approvals/nodes.py"])
        self.assertEqual([site["path"] for site in approvals["Command"]], ["src/desk/approvals/nodes.py"])
        planning = features["planning"]["parts"][0]["call_sites"]
        self.assertEqual([(site["path"], site["in_package"]) for site in planning], [("src/desk/graph.py", False)])
        self.assertEqual(features["memory"]["checkpointer_calls_in_memory_modules"], [])
        self.assertEqual(report["demo_driver"]["modules"], ["evals/release/demo_driver.py"])
        self.assertEqual(report["branches"]["id_pattern_check"]["names_checked"], 3)

    def test_main_writes_a_new_report_and_sets_the_exit_status(self) -> None:
        out = self.root.parent / "report.json"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(feature_reach.main(["--root", str(self.root), "--out", str(out)]), 0)
        self.assertTrue(json.loads(out.read_text(encoding="ascii"))["passed"])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(feature_reach.main(["--root", str(self.root), "--out", str(out)]), 2)
            missing = self.root.parent / "absent"
            self.assertEqual(feature_reach.main(["--root", str(missing), "--out", str(out) + ".2"]), 2)
        write(self.root, {"evals/release/demo_driver.py": None})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(feature_reach.main(["--root", str(self.root), "--out", str(out) + ".3"]), 1)


class FeatureReachTest(FixtureCase):
    def test_unreachable_feature_package_fails(self) -> None:
        graph = BASE_TREE["src/desk/graph.py"].replace("from .retrieval import search\n", "")
        report = self.scan({"src/desk/graph.py": graph.replace(", search,", ",")})
        retrieval = by_name(report, "retrieval:")
        self.assertFalse(retrieval["passed"])
        self.assertIn(
            "no module of src/desk/retrieval/ is reachable from an entry point", retrieval["detail"]["problems"]
        )
        self.assertEqual(self.failed(report), {retrieval["name"]})
        self.assertIn("src/desk/retrieval/search.py", report["reach"]["unreachable_src_modules"])

    def test_missing_entry_point_is_a_finding(self) -> None:
        report = self.scan({"src/gate/__main__.py": None})
        entry = by_name(report, ENTRY)
        self.assertFalse(entry["passed"])
        self.assertIn("the entry point src/gate/__main__.py of gate is missing", entry["detail"]["problems"])
        self.assertFalse(by_name(report, "memory:")["passed"], "gate's memory writes are no longer reachable")

    def test_image_list_that_differs_from_the_entry_points_is_a_finding(self) -> None:
        context = BASE_TREE["deploy/build_context.py"].replace('"tick")', '"tick", "worker")')
        problems = by_name(self.scan({"deploy/build_context.py": context}), ENTRY)["detail"]["problems"]
        self.assertTrue(any("IMAGES" in problem for problem in problems), problems)

    def test_checkpointer_call_in_a_memory_module_fails(self) -> None:
        recall = (
            "from langgraph.checkpoint.postgres import PostgresSaver\n"
            + BASE_TREE["src/desk/memory/recall.py"]
            + "SAVER = PostgresSaver\n"
        )
        memory = by_name(self.scan({"src/desk/memory/recall.py": recall}), "memory:")
        self.assertFalse(memory["passed"])
        joined = " ".join(memory["detail"]["problems"])
        self.assertIn("src/desk/memory/recall.py:1 imports langgraph.checkpoint.postgres", joined)
        self.assertIn("references PostgresSaver", joined)

    def test_get_state_in_a_module_naming_a_memory_table_fails(self) -> None:
        probe = 'def peek(graph, config):\n    graph.get_state(config)\n    return "SELECT 1 FROM memory.precedents"\n'
        app = BASE_TREE["src/desk/app.py"].replace("from . import graph\n", "from . import graph, probe\n")
        memory = by_name(self.scan({"src/desk/probe.py": probe, "src/desk/app.py": app}), "memory:")
        self.assertIn("src/desk/probe.py:2 calls .get_state()", memory["detail"]["problems"])

    def test_a2a_needs_a_call_on_each_side(self) -> None:
        report = self.scan({"src/counterparty/app.py": "def create_app():\n    return None\n"})
        a2a = by_name(report, "a2a:")
        self.assertIn(
            "no reachable module of src/counterparty/ calls the a2a package (a2a-sdk)", a2a["detail"]["problems"]
        )

    def test_approvals_need_both_interrupt_and_command(self) -> None:
        nodes = "from langgraph.types import interrupt\n\n\ndef ask(value):\n    return interrupt(value)\n"
        approvals = by_name(self.scan({"src/desk/approvals/nodes.py": nodes}), "approvals:")
        self.assertIn("no reachable module in or wired to the package calls Command", approvals["detail"]["problems"])


class HarnessTest(FixtureCase):
    def findings(self, report: Mapping[str, Any], section: str = "harness") -> list[dict[str, Any]]:
        return [item for row in report[section]["per_module"] for item in row["src_findings"]]

    def test_import_inside_a_function_is_caught(self) -> None:
        planted = "import json\n\n\ndef late():\n    from desk.x import y\n\n    return json, y\n"
        report = self.scan({"evals/harness/planted.py": planted})
        self.assertFalse(by_name(report, HARNESS)["passed"])
        found = self.findings(report)
        self.assertEqual(len(found), 1)
        self.assertEqual(
            {name: found[0][name] for name in ("file", "line", "imports", "in_function", "kind")},
            {
                "file": "evals/harness/planted.py",
                "line": 5,
                "imports": "desk.x.y",
                "in_function": True,
                "kind": "import",
            },
        )

    def test_other_forms_of_reaching_src_are_caught(self) -> None:
        planted = (
            "import importlib\n"
            "import sys\n"
            "from pathlib import Path\n"
            "from typing import TYPE_CHECKING\n"
            "\n"
            "if TYPE_CHECKING:\n"
            "    from gate.app import create_app\n"
            "SOURCE = Path(__file__).parent / 'src'\n"
            "sys.path.insert(0, str(SOURCE))\n"
            "MODULE = importlib.import_module('servicekit.config')\n"
            "PROGRAM = '''\n"
            "import json\n"
            "from counterparty.app import create_app\n"
            "'''\n"
        )
        found = self.findings(self.scan({"evals/harness/planted.py": planted}))
        kinds = {(item["line"], item["kind"], item["imports"]) for item in found}
        self.assertEqual(
            kinds,
            {
                (7, "type-checking import", "gate.app.create_app"),
                (9, "sys.path entry of src", "sys.path.insert"),
                (10, "dynamic import (importlib.import_module)", "servicekit.config"),
                (11, "string program import", "counterparty.app"),
            },
        )

    def test_reaching_src_through_a_deploy_module_is_caught(self) -> None:
        planted = "from deploy import migrate\n\nRUN = migrate.main\n"
        report = self.scan({"evals/harness/planted.py": planted})
        self.assertFalse(by_name(report, HARNESS)["passed"])
        found = self.findings(report)
        self.assertEqual(len(found), 1)
        self.assertEqual(
            (found[0]["file"], found[0]["line"], found[0]["imports"]), ("deploy/migrate.py", 2, "desk.embedding.load")
        )
        self.assertEqual(found[0]["via"], ["evals/harness/planted.py:1 imports deploy.migrate"])

    def test_demo_driver_absent_fails_and_never_passes(self) -> None:
        report = self.scan({"evals/release/demo_driver.py": None})
        driver = by_name(report, DRIVER)
        self.assertFalse(driver["passed"])
        self.assertTrue(driver["detail"]["problems"][0].startswith("no demo driver module"))
        self.assertFalse(report["demo_driver"]["present"])

    def test_demo_driver_reaching_src_through_the_harness_is_caught(self) -> None:
        harness = "def embed():\n    from desk.embedding import load\n\n    return load\n"
        driver = "from evals.harness import helper\n\nRUN = helper.embed\n"
        report = self.scan({"evals/harness/helper.py": harness, "evals/release/demo_driver.py": driver})
        found = self.findings(report, "demo_driver")
        self.assertEqual([(item["file"], item["line"]) for item in found], [("evals/harness/helper.py", 2)])
        self.assertEqual(found[0]["via"], ["evals/release/demo_driver.py:1 imports evals.harness.helper"])
        self.assertFalse(by_name(report, DRIVER)["passed"])


class BranchTest(FixtureCase):
    def test_branch_on_demo_word_is_caught(self) -> None:
        planted = 'def route(mode):\n    if mode == "demo":\n        return 1\n    return 0\n'
        report = self.scan({"src/desk/planning/modes.py": planted})
        problems = by_name(report, DEMO)["detail"]["problems"]
        self.assertEqual(problems, ["src/desk/planning/modes.py line 2: demo"])

    def test_demo_environment_variable_is_caught(self) -> None:
        planted = 'import os\n\nFAST = os.environ.get("A4_DEMO_SHORTCUT") == "1"\n'
        problems = by_name(self.scan({"src/gate/flags.py": planted}), DEMO)["detail"]["problems"]
        self.assertEqual(problems, ["src/gate/flags.py names A4_DEMO_SHORTCUT"])

    def test_case_id_branches_are_caught(self) -> None:
        planted = (
            "def special(case_id, ids):\n"
            '    if case_id == "dev-013":\n'
            "        return 1\n"
            "    match case_id:\n"
            '        case "dev-s01":\n'
            "            return 2\n"
            '    picked = [item for item in ids if item.startswith("dev-")]\n'
            '    return 3 if case_id in {"rerun-004"} else picked\n'
        )
        report = self.scan({"src/desk/planning/special.py": planted})
        problems = by_name(report, CASE)["detail"]["problems"]
        self.assertEqual(
            sorted(problems),
            sorted(
                [
                    "src/desk/planning/special.py:2 dev-013",
                    "src/desk/planning/special.py:5 dev-s01",
                    "src/desk/planning/special.py:7 dev-",
                    "src/desk/planning/special.py:8 rerun-004",
                ]
            ),
        )
        self.assertTrue(by_name(report, DEMO)["passed"])

    def test_case_id_pattern_covers_the_project_shapes(self) -> None:
        for good in ("dev-013", "dev-s01", "dev-s01-2", "demo-1", "demo-120", "sealed-120", "rerun-007"):
            self.assertIsNotNone(feature_reach.CASE_ID.fullmatch(good), good)
        for other in ("dev-13", "demo-0", "dev-s1", "a4-dev-0130", "devs-013", "dev-0131"):
            self.assertIsNone(feature_reach.CASE_ID.search(other), other)

    def test_task_file_outside_the_pattern_is_a_finding(self) -> None:
        report = self.scan({"evals/tasks/dev/case-a.json": "{}\n"})
        self.assertIn(
            "the case-id pattern does not match the task file case-a", by_name(report, CASE)["detail"]["problems"]
        )

    def test_unparsable_module_is_a_finding(self) -> None:
        report = self.scan({"src/desk/broken.py": "def broken(:\n"})
        self.assertEqual(by_name(report, PARSES)["detail"]["problems"], ["src/desk/broken.py: SyntaxError"])


class RepositoryEntryPointTest(unittest.TestCase):
    def test_entry_point_list_matches_the_image_staging(self) -> None:
        """The entry-point constant agrees with deploy/build_context.py and every entry module of this tree."""
        listed = [entry.path for entry in feature_reach.ENTRY_POINTS] + [feature_reach.BUILD_CONTEXT]
        tree = feature_reach.Tree(
            origin="directory",
            rev=None,
            prefix="",
            listed=listed,
            fetch=lambda path: (ASSIGNMENT_ROOT / path).read_bytes(),
        )
        scan = feature_reach.parse_tree(tree)
        rows, findings, starts = feature_reach.entry_points(scan)
        self.assertEqual(findings, [])
        self.assertTrue(all(row["present"] for row in rows))
        self.assertIn("desk.__main__", starts)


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
class SealedGitTest(unittest.TestCase):
    """A throwaway repository whose assignment directory holds sealed paths beside the passing fixture tree."""

    SEALED_FILES: ClassVar[dict[str, str]] = {
        "evals/tasks/sealed/sealed-001.py": "this is not python (\n",
        "evals/sealed_set/run.py": "from desk.app import create_app\n",
        "evals/manifests/sealed.json": "{}\n",
    }

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repository = Path(directory.name) / "repo"
        self.app = self.repository / "assignment4"
        self.repository.mkdir()
        run_git(self.repository, "init", "--quiet", "--initial-branch=main")
        write(self.app, {**BASE_TREE, **self.SEALED_FILES})
        run_git(self.repository, "add", "--all")
        run_git(self.repository, "commit", "--quiet", "--message", "Fixture")
        self.commit = run_git(self.repository, "rev-parse", "HEAD")

    def test_sealed_paths_are_never_read(self) -> None:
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
            report = feature_reach.check(tree)
        self.assertEqual(tree.rev, self.commit)
        self.assertRegex(report["tree"]["rev"], re.compile(r"^[0-9a-f]{40}$"))
        self.assertEqual(report["tree"]["sealed_paths_skipped"], len(self.SEALED_FILES))
        self.assertEqual(report["tree"]["sealed_paths_read"], 0)
        self.assertEqual(report["tree"]["sealed_reads_refused"], 0)
        self.assertFalse([path for path in tree.paths if "sealed" in path])
        shows = [arguments for arguments in calls if arguments[0] == "show"]
        self.assertTrue(shows)
        self.assertFalse([arguments for arguments in calls if any("sealed" in part for part in arguments)])
        self.assertTrue(by_name(report, SEALED)["passed"])
        self.assertTrue(by_name(report, PARSES)["passed"], "the unparsable sealed module was never read")
        self.assertTrue(report["passed"])

    def test_tree_refuses_a_sealed_read(self) -> None:
        with mock.patch.dict(os.environ, git_environment(), clear=True):
            tree = feature_reach.open_git_tree(self.app, self.commit)
            with self.assertRaises(feature_reach.SealedPathError):
                tree.read("evals/tasks/sealed/sealed-001.py")
        self.assertEqual(tree.sealed_refused, 1)
        self.assertEqual(tree.read_count, 0)

    def test_bad_revision_is_an_input_error(self) -> None:
        with mock.patch.dict(os.environ, git_environment(), clear=True), self.assertRaises(feature_reach.TreeError):
            feature_reach.open_git_tree(self.app, "no-such-branch")


if __name__ == "__main__":
    unittest.main()
