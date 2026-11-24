"""Tests of the persistence lint, deploy/persistence_lint.py. Standard library only.

The planted tree under tests/app_fixtures/deploy/lint_planted holds every finding kind of a full tree
exactly once; the clean tree under lint_clean holds the near misses that must give none. Python
sources there are stored as .py.txt, so no tool treats them as code; each test copies a tree into a
temporary directory and drops the .txt suffix. The kinds that need a broken tree (no compose file,
a compose file outside the subset, a source file ast cannot read) are written inline. The real tree
is the assignment itself, whose src/ other milestones keep writing: the lint runs on whatever is
there.

Checks: T-DEP-08
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import textwrap
import unittest
from collections import Counter
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import persistence_lint  # noqa: E402
from deploy.persistence_lint import Finding, lint_source, lint_tree  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "app_fixtures" / "deploy"
PLANTED_KINDS = {
    "graph-without-checkpointer",
    "in-memory-checkpointer",
    "in-memory-store",
    "module-level-store",
    "file-write-outside-tmpfs",
    "app-service-not-read-only",
    "app-service-without-tmpfs",
    "app-service-volume",
    "app-service-env-file",
    "no-named-database-volume",
    "no-cloud-sql-definition",
}
BROKEN_TREE_KINDS = {"compose-missing", "compose-unparsable", "source-unparsable"}


class FixtureTree:
    """A fixture tree copied into a temporary directory, with .py.txt files renamed to .py."""

    def __init__(self, name: str) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.root = Path(self._directory.name) / name
        shutil.copytree(FIXTURES / name, self.root)
        for path in sorted(self.root.rglob("*.py.txt")):
            path.rename(path.with_name(path.name.removesuffix(".txt")))

    def close(self) -> None:
        self._directory.cleanup()


def kinds(findings: list[Finding]) -> Counter[str]:
    return Counter(finding.kind for finding in findings)


class PlantedTreeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tree = FixtureTree("lint_planted")
        self.addCleanup(self.tree.close)
        self.findings = lint_tree(self.tree.root)

    def test_every_planted_kind_is_found_exactly_once(self) -> None:
        self.assertEqual(kinds(self.findings), Counter(dict.fromkeys(PLANTED_KINDS, 1)))

    def test_each_source_finding_points_at_its_line(self) -> None:
        located = {(finding.kind, finding.path, finding.line) for finding in self.findings}
        self.assertIn(("graph-without-checkpointer", "src/badapp/graph.py", 8), located)
        self.assertIn(("in-memory-checkpointer", "src/badapp/graph.py", 9), located)
        self.assertIn(("in-memory-store", "src/badapp/graph.py", 10), located)
        self.assertIn(("module-level-store", "src/badapp/state.py", 5), located)
        self.assertIn(("file-write-outside-tmpfs", "src/badapp/state.py", 13), located)

    def test_each_compose_finding_names_the_service_that_breaks_its_rule(self) -> None:
        messages = {finding.kind: finding.message for finding in self.findings}
        self.assertIn("writable", messages["app-service-not-read-only"])
        self.assertIn("mounted", messages["app-service-volume"])
        self.assertIn("without-tmpfs", messages["app-service-without-tmpfs"])
        self.assertIn("shared-env", messages["app-service-env-file"])

    def test_the_planted_and_broken_trees_cover_every_kind_of_the_lint(self) -> None:
        self.assertEqual(PLANTED_KINDS | BROKEN_TREE_KINDS, set(persistence_lint.KINDS))

    def test_the_command_line_writes_the_findings_list_as_json_and_fails(self) -> None:
        out = Path(self.tree.root.parent) / "findings.json"
        status = persistence_lint.main(["--root", str(self.tree.root), "--out", str(out)])
        self.assertEqual(status, 1)
        report = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(report["schema"], persistence_lint.SCHEMA)
        self.assertEqual(report["check"], "T-DEP-08")
        self.assertFalse(report["passed"])
        self.assertEqual(report["finding_count"], len(PLANTED_KINDS))
        with contextlib.redirect_stderr(io.StringIO()) as complaint:
            again = persistence_lint.main(["--root", str(self.tree.root), "--out", str(out)])
        self.assertEqual(again, 2)
        self.assertIn("FileExistsError", complaint.getvalue())


class CleanTreeTests(unittest.TestCase):
    def test_the_near_misses_give_no_finding(self) -> None:
        tree = FixtureTree("lint_clean")
        self.addCleanup(tree.close)
        self.assertEqual(lint_tree(tree.root), [])

    def test_the_command_line_passes_on_the_clean_tree(self) -> None:
        tree = FixtureTree("lint_clean")
        self.addCleanup(tree.close)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            status = persistence_lint.main(["--root", str(tree.root)])
        self.assertEqual(status, 0)
        self.assertTrue(json.loads(printed.getvalue())["passed"])


class BrokenTreeTests(unittest.TestCase):
    def setUp(self) -> None:
        tree = FixtureTree("lint_clean")
        self.addCleanup(tree.close)
        self.root = tree.root

    def test_a_missing_compose_file_is_a_finding(self) -> None:
        (self.root / persistence_lint.COMPOSE_FILE).unlink()
        self.assertEqual(kinds(lint_tree(self.root)), Counter({"compose-missing": 1}))

    def test_a_compose_file_outside_the_subset_is_a_finding(self) -> None:
        (self.root / persistence_lint.COMPOSE_FILE).write_text("services:\n  app: &anchor\n", encoding="ascii")
        self.assertIn("compose-unparsable", kinds(lint_tree(self.root)))

    def test_a_source_file_that_ast_cannot_read_is_a_finding(self) -> None:
        (self.root / "src" / "goodapp" / "broken.py").write_text("def broken(:\n", encoding="ascii")
        self.assertEqual(kinds(lint_tree(self.root)), Counter({"source-unparsable": 1}))


def source_kinds(code: str) -> Counter[str]:
    return kinds(lint_source(textwrap.dedent(code), "src/example.py"))


class SourceRuleTests(unittest.TestCase):
    def test_a_checkpointer_passed_through_keyword_expansion_is_not_visible(self) -> None:
        code = """
            from langgraph.graph import StateGraph as Builder

            def build(options):
                return Builder(dict).compile(**options)
        """
        self.assertEqual(source_kinds(code), Counter({"graph-without-checkpointer": 1}))

    def test_a_checkpointer_set_to_none_is_no_checkpointer(self) -> None:
        code = """
            from langgraph.graph import StateGraph

            class Agent:
                def __init__(self) -> None:
                    self.builder = StateGraph(dict)
                    self.app = self.builder.compile(checkpointer=None)
        """
        self.assertEqual(source_kinds(code), Counter({"graph-without-checkpointer": 1}))

    def test_a_compile_that_is_not_a_graph_is_ignored(self) -> None:
        code = """
            import re

            PATTERN = re.compile("a+")
            template = environment.compile("x")
        """
        self.assertEqual(source_kinds(code), Counter())

    def test_every_in_memory_reference_counts_once_per_line(self) -> None:
        code = """
            from langgraph.checkpoint.memory import InMemorySaver, MemorySaver

            saver = MemorySaver()
        """
        self.assertEqual(source_kinds(code), Counter({"in-memory-checkpointer": 2}))

    def test_a_cache_label_needs_a_reason(self) -> None:
        unlabelled = """
            CACHE = {}  # a4-cache:

            def put(key, value):
                CACHE[key] = value
        """
        labelled = unlabelled.replace("# a4-cache:", "# a4-cache: parsed templates, rebuilt on start")
        self.assertEqual(source_kinds(unlabelled), Counter({"module-level-store": 1}))
        self.assertEqual(source_kinds(labelled), Counter())

    def test_every_kind_of_run_time_write_makes_a_module_level_store(self) -> None:
        writes = (
            "ITEMS.append(1)",
            "ITEMS.setdefault('a', 1)",
            "ITEMS['a'] = 1",
            "del ITEMS['a']",
            "ITEMS |= {'a': 1}",
            "global ITEMS\n    ITEMS = {}",
        )
        for write in writes:
            with self.subTest(write=write):
                code = f"ITEMS = dict()\n\ndef change():\n    {write}\n"
                self.assertEqual(kinds(lint_source(code, "src/example.py")), Counter({"module-level-store": 1}))

    def test_a_container_that_is_only_read_is_a_constant(self) -> None:
        code = """
            ROLES = {"desk": "desk_rw", "gate": "gate_rw"}
            NAMES = [name for name in ROLES]

            def role(service):
                return ROLES.get(service)
        """
        self.assertEqual(source_kinds(code), Counter())

    def test_writes_whose_target_is_not_provably_under_the_tmpfs_are_findings(self) -> None:
        writes = (
            "open(path, 'w')",
            "open('/srv/out.txt', mode='a')",
            "open('/tmp/../srv/x', mode)",
            "io.open('/var/out', 'wb')",
            "os.open('/var/out', os.O_WRONLY | os.O_CREAT)",
            "Path('/data/out').open('w')",
            "Path(path).write_bytes(b'')",
            "Path('/tmpfiles/x').write_text('')",
        )
        for write in writes:
            with self.subTest(write=write):
                code = f"import io, os\nfrom pathlib import Path\n\ndef save(path, mode):\n    {write}\n"
                self.assertEqual(kinds(lint_source(code, "src/example.py")), Counter({"file-write-outside-tmpfs": 1}))

    def test_reads_and_writes_under_the_tmpfs_are_not_findings(self) -> None:
        code = """
            import os
            import tempfile
            from pathlib import Path
            from tempfile import NamedTemporaryFile

            def work(path, data):
                open(path).read()
                open(path, "rb").read()
                Path(path).open().read()
                os.open(path, os.O_RDONLY)
                open(f"/tmp/{os.getpid()}.log", "a").write("x")
                Path("/tmp", "x").write_text("y")
                os.path.join("/tmp", "y")
                with NamedTemporaryFile() as handle:
                    open(handle.name, "wb").write(data)
                Path(tempfile.gettempdir()).joinpath("z").write_bytes(data)
        """
        self.assertEqual(source_kinds(code), Counter())

    def test_the_tmpfs_paths_come_from_the_compose_file(self) -> None:
        code = "from pathlib import Path\n\nPath('/scratch/out').write_text('x')\n"
        self.assertEqual(kinds(lint_source(code, "src/example.py")), Counter({"file-write-outside-tmpfs": 1}))
        self.assertEqual(kinds(lint_source(code, "src/example.py", ("/tmp", "/scratch"))), Counter())


class ComposeRuleTests(unittest.TestCase):
    def test_a_database_without_a_declared_volume_is_a_finding(self) -> None:
        compose = textwrap.dedent(
            """\
            services:
              db:
                image: postgres:17
                volumes:
                  - db-data:/var/lib/postgresql/data
            """
        )
        findings, _ = persistence_lint.lint_compose(compose)
        self.assertEqual(kinds(findings), Counter({"no-named-database-volume": 1}))

    def test_the_long_volume_syntax_counts_as_a_named_database_volume(self) -> None:
        compose = textwrap.dedent(
            """\
            services:
              db:
                image: pgvector/pgvector:pg17
                volumes:
                  - type: volume
                    source: db-data
                    target: /var/lib/postgresql/data
            volumes:
              db-data:
                labels:
                  app: example
            """
        )
        findings, tmpfs = persistence_lint.lint_compose(compose)
        self.assertEqual(findings, [])
        self.assertEqual(tmpfs, persistence_lint.DEFAULT_TMPFS)


class RealTreeTests(unittest.TestCase):
    def test_the_assignment_tree_has_no_finding(self) -> None:
        findings = lint_tree(ASSIGNMENT_ROOT)
        self.assertEqual([finding.as_dict() for finding in findings], [])

    def test_the_real_compose_file_gives_the_tmpfs_path_of_the_lint(self) -> None:
        text = (ASSIGNMENT_ROOT / persistence_lint.COMPOSE_FILE).read_text(encoding="utf-8")
        findings, tmpfs = persistence_lint.lint_compose(text)
        self.assertEqual(findings, [])
        self.assertEqual(tmpfs, ("/tmp",))


if __name__ == "__main__":
    unittest.main()
