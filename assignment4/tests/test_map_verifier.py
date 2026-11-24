"""Tests for scripts/verify_map.py, the verifier of the README's Capability-to-Code Map. Standard library only.

The fixtures under tests/app_fixtures/map/ are small READMEs with the source files they cite: six faulty maps, one
per kind of false row that check T-GATE-70 names, and one valid map. Their Python files are valid modules whose
names do not match test*.py, so unittest discovery never imports them. The other tests write throwaway maps to a
temporary directory; nothing here reads the README of the assignment.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))

import verify_map  # noqa: E402

SCRIPT = ASSIGNMENT_ROOT / "scripts" / "verify_map.py"
FIXTURES = Path(__file__).resolve().parent / "app_fixtures" / "map"
# Each faulty fixture directory with the one reason code that its one row must be rejected with.
FAULTY = {
    "missing_file": verify_map.MISSING_FILE,
    "end_beyond_file": verify_map.END_BEYOND_FILE,
    "start_after_end": verify_map.START_AFTER_END,
    "symbol_outside_range": verify_map.SYMBOL_OUTSIDE_RANGE,
    "symbol_in_comment_or_string": verify_map.SYMBOL_NOT_DEFINED,
    "malformed_citation": verify_map.MALFORMED_CITATION,
}
VALID = "valid"
HEADER = (
    "| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function |"
    " Notes / Scope |\n| --- | --- | --- | --- | --- |\n"
)
SOURCE = '''"""A throwaway module for one map test."""


def decorate(function: object) -> object:
    return function


@decorate
def handle_case(case_id: str) -> str:
    return case_id


class CaseDesk:
    def open_case(self) -> None:
        return None
'''


def write_tree(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")


def map_readme(*rows: str, heading: str = "## Capability-to-Code Map") -> str:
    return f"# Throwaway README\n\n{heading}\n\n{HEADER}" + "".join(f"{row}\n" for row in rows)


def row(source: str, symbol: str) -> str:
    return f"| Guardrail 1 | A claim | {source} | {symbol} | A note. |"


class TemporaryTreeCase(unittest.TestCase):
    """A temporary directory per test, with a helper that verifies a README written into it."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def codes(self, readme: str, files: dict[str, str] | None = None) -> list[str]:
        write_tree(self.root, {"README.md": readme, **(files or {})})
        return [problem.code for problem in verify_map.verify(self.root / "README.md")]


class FixtureMapTests(unittest.TestCase):
    """The verifier rejects each faulty fixture map with its own reason and accepts the valid one.

    Checks: T-GATE-70
    """

    def test_the_fixture_set_holds_six_faulty_maps_and_one_valid_map(self) -> None:
        found = sorted(path.name for path in FIXTURES.iterdir() if path.is_dir())
        self.assertEqual(found, sorted([*FAULTY, VALID]))
        for name in found:
            self.assertTrue((FIXTURES / name / "README.md").is_file(), name)

    def test_each_faulty_fixture_is_rejected_with_its_reason(self) -> None:
        rejected = 0
        for name, reason in FAULTY.items():
            with self.subTest(fixture=name):
                problems = verify_map.verify(FIXTURES / name / "README.md")
                self.assertEqual([(problem.row, problem.code) for problem in problems], [(1, reason)])
                self.assertTrue(problems[0].detail)
                rejected += 1
        self.assertEqual(rejected, 6)

    def test_the_valid_fixture_is_accepted(self) -> None:
        readme = FIXTURES / VALID / "README.md"
        self.assertEqual(verify_map.verify(readme), [])
        rows, problems = verify_map.check(readme)
        self.assertEqual((rows, problems), (5, []))

    def test_the_command_exits_1_with_one_line_per_problem_and_0_on_the_valid_map(self) -> None:
        for name, reason in FAULTY.items():
            with self.subTest(fixture=name):
                completed = self.run_script(FIXTURES / name / "README.md")
                self.assertEqual(completed.returncode, 1, completed.stderr)
                lines = completed.stdout.splitlines()
                self.assertEqual(len(lines), 1, completed.stdout)
                self.assertTrue(lines[0].startswith(f"row 1, line 9: {reason}: "), lines[0])
        completed = self.run_script(FIXTURES / VALID / "README.md")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("passes: 5 row(s)", completed.stdout)

    def test_the_command_refuses_unknown_arguments_with_exit_status_2(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "--no-such-option"], capture_output=True, text=True, check=False
        )
        self.assertEqual(completed.returncode, 2)

    def run_script(self, readme: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(SCRIPT), str(readme)], capture_output=True, text=True, check=False)


class CitationParserTests(unittest.TestCase):
    """The citation parser accepts the sample's forms and reports every malformed citation.

    Checks: T-GATE-70
    """

    def test_the_sample_cells_parse(self) -> None:
        cell = "Dockerfile, deploy/cloudrun.yaml, src/memory/store.py (L45-L92)"
        citations, errors = verify_map.parse_citations(cell)
        self.assertEqual(errors, [])
        self.assertEqual(
            citations,
            [
                verify_map.Citation("Dockerfile"),
                verify_map.Citation("deploy/cloudrun.yaml"),
                verify_map.Citation("src/memory/store.py", 45, 92),
            ],
        )
        self.assertEqual(
            verify_map.parse_citations("evals/adversarial_logs.json")[0][0].path, "evals/adversarial_logs.json"
        )
        self.assertEqual(verify_map.parse_citation("`src/a.py` (L1-L2)"), verify_map.Citation("src/a.py", 1, 2))
        self.assertEqual(verify_map.parse_citation("`src/a.py (L3-L3)`"), verify_map.Citation("src/a.py", 3, 3))

    def test_malformed_citations_are_reported(self) -> None:
        malformed = [
            "",
            "/abs/store.py (L1-L2)",
            "C:/store.py",
            "../store.py",
            "src/../store.py",
            "src//store.py",
            "./store.py",
            "src/",
            "src\\store.py",
            "src/store.py (L1:L4)",
            "src/store.py (L1-4)",
            "src/store.py (lines 1-4)",
            "src/store.py ( L1-L4 )",
            "src/store.py (L0-L4)",
            "src/store.py(L1-L4)",
            "src/store.py L1-L4",
            "src/store.py (L1-L4) extra",
            "src/store.py (L1-L2, L4-L5)",
            "[store](src/store.py)",
            "src/my store.py",
        ]
        for text in malformed:
            with self.subTest(citation=text), self.assertRaises(verify_map.CitationError):
                verify_map.parse_citation(text)

    def test_a_cell_reports_each_malformed_piece_and_keeps_the_rest(self) -> None:
        citations, errors = verify_map.parse_citations("src/a.py (L1-L2), , ../b.py, src/c.py (L1-L2, L4-L5)")
        self.assertEqual(citations, [verify_map.Citation("src/a.py", 1, 2)])
        self.assertEqual(len(errors), 3)

    def test_key_cells_parse_to_dotted_names(self) -> None:
        self.assertEqual(verify_map.parse_symbol("review_interrupt()"), "review_interrupt")
        self.assertEqual(verify_map.parse_symbol("DurableFirestoreStore"), "DurableFirestoreStore")
        self.assertEqual(verify_map.parse_symbol("`ScopeGuard.enforce_scope()`"), "ScopeGuard.enforce_scope")
        for cell in ("", "Cloud Run service", "run()()", "a..b", "enforce_scope(x)", "1st"):
            with self.subTest(cell=cell):
                self.assertIsNone(verify_map.parse_symbol(cell))


class MapReadingTests(TemporaryTreeCase):
    """The verifier finds the map table and checks each row's files, ranges and key symbol.

    Checks: T-GATE-70
    """

    def test_a_readme_without_the_heading_has_no_map(self) -> None:
        self.assertEqual(self.codes("# Title\n\nNo map here.\n"), [verify_map.MAP_MISSING])

    def test_a_heading_inside_a_code_fence_does_not_count(self) -> None:
        readme = "# Title\n\n```markdown\n## Capability-to-Code Map\n\n" + HEADER + "```\n"
        self.assertEqual(self.codes(readme), [verify_map.MAP_MISSING])

    def test_a_heading_without_a_table_before_the_next_heading_has_no_map(self) -> None:
        readme = "## Capability-to-Code Map\n\nProse only.\n\n## Next\n\n" + HEADER
        self.assertEqual(self.codes(readme), [verify_map.MAP_MISSING])

    def test_a_setext_heading_and_a_closing_sequence_are_headings(self) -> None:
        files = {"src/desk.py": SOURCE}
        line = row("src/desk.py (L8-L10)", "handle_case()")
        self.assertEqual(
            self.codes(map_readme(line, heading="Capability-to-Code Map\n----------------------"), files), []
        )
        self.assertEqual(self.codes(map_readme(line, heading="### capability-to-code  map ###"), files), [])

    def test_a_second_map_heading_is_reported(self) -> None:
        files = {"src/desk.py": SOURCE}
        readme = map_readme(row("src/desk.py (L8-L10)", "handle_case")) + "\n## Capability-to-Code Map\n"
        self.assertEqual(self.codes(readme, files), [verify_map.MAP_DUPLICATE])

    def test_a_table_without_the_sample_columns_is_malformed(self) -> None:
        readme = "## Capability-to-Code Map\n\n| Category | Source |\n| --- | --- |\n| A | src/desk.py |\n"
        self.assertEqual(self.codes(readme), [verify_map.MALFORMED_TABLE])
        readme = "## Capability-to-Code Map\n\n" + HEADER.splitlines()[0] + "\n| A | B |\n"
        self.assertEqual(self.codes(readme), [verify_map.MALFORMED_TABLE])

    def test_a_row_with_the_wrong_number_of_cells_is_malformed(self) -> None:
        readme = map_readme("| Guardrail 1 | A claim | src/desk.py (L8-L10) | handle_case |")
        self.assertEqual(self.codes(readme, {"src/desk.py": SOURCE}), [verify_map.MALFORMED_ROW])

    def test_an_escaped_pipe_stays_inside_its_cell(self) -> None:
        line = "| Guardrail 1 | A \\| B | src/desk.py (L8-L10) | handle_case | Note \\| more |"
        self.assertEqual(self.codes(map_readme(line), {"src/desk.py": SOURCE}), [])

    def test_the_keyword_line_of_a_decorated_def_counts_and_the_decorator_line_does_not(self) -> None:
        files = {"src/desk.py": SOURCE}
        self.assertEqual(self.codes(map_readme(row("src/desk.py (L9-L10)", "handle_case")), files), [])
        outside = [verify_map.SYMBOL_OUTSIDE_RANGE]
        self.assertEqual(self.codes(map_readme(row("src/desk.py (L1-L8)", "handle_case")), files), outside)

    def test_a_method_must_belong_to_the_named_class(self) -> None:
        files = {"src/desk.py": SOURCE}
        self.assertEqual(self.codes(map_readme(row("src/desk.py (L13-L15)", "CaseDesk.open_case()")), files), [])
        missing = [verify_map.SYMBOL_NOT_DEFINED]
        self.assertEqual(self.codes(map_readme(row("src/desk.py (L1-L15)", "CaseDesk.handle_case")), files), missing)
        self.assertEqual(self.codes(map_readme(row("src/desk.py (L1-L15)", "Other.open_case")), files), missing)

    def test_a_python_citation_needs_a_range_and_other_files_do_not(self) -> None:
        files = {"src/desk.py": SOURCE, "deploy/service.yaml": "a: 1\nb: 2\n"}
        readme = map_readme(row("src/desk.py", "handle_case"))
        self.assertEqual(self.codes(readme, files), [verify_map.RANGE_MISSING])
        readme = map_readme(row("deploy/service.yaml, src/desk.py (L8-L10)", "handle_case"))
        self.assertEqual(self.codes(readme, files), [])
        readme = map_readme(row("deploy/service.yaml (L1-L3), src/desk.py (L8-L10)", "handle_case"))
        self.assertEqual(self.codes(readme, files), [verify_map.END_BEYOND_FILE])

    def test_a_row_without_a_ranged_python_citation_cannot_define_its_symbol(self) -> None:
        readme = map_readme(row("deploy/service.yaml", "run_eval_suite()"))
        self.assertEqual(self.codes(readme, {"deploy/service.yaml": "a: 1\n"}), [verify_map.NO_CODE_CITATION])

    def test_a_malformed_key_cell_is_reported(self) -> None:
        readme = map_readme(row("src/desk.py (L8-L10)", "the desk service"))
        self.assertEqual(self.codes(readme, {"src/desk.py": SOURCE}), [verify_map.MALFORMED_SYMBOL])

    def test_a_cited_python_file_that_does_not_parse_is_reported(self) -> None:
        readme = map_readme(row("src/broken.py (L1-L2)", "handle_case"))
        files = {"src/broken.py": "def handle_case(:\n    pass\n"}
        self.assertEqual(self.codes(readme, files), [verify_map.UNPARSABLE_SOURCE])

    def test_a_directory_is_not_a_file(self) -> None:
        readme = map_readme(row("src (L1-L2), src/desk.py (L8-L10)", "handle_case"))
        self.assertEqual(self.codes(readme, {"src/desk.py": SOURCE}), [verify_map.NOT_A_FILE])

    def test_letter_case_counts_on_every_file_system(self) -> None:
        readme = map_readme(row("src/Desk.py (L8-L10)", "handle_case"))
        self.assertEqual(self.codes(readme, {"src/desk.py": SOURCE}), [verify_map.MISSING_FILE])

    def test_a_symbolic_link_out_of_the_readme_directory_is_reported(self) -> None:
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        target = Path(outside.name) / "desk.py"
        target.write_text(SOURCE, encoding="ascii")
        (self.root / "src").mkdir()
        try:
            (self.root / "src" / "desk.py").symlink_to(target)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"symbolic links are not available: {error.__class__.__name__}")
        readme = map_readme(row("src/desk.py (L8-L10)", "handle_case"))
        self.assertEqual(self.codes(readme), [verify_map.PATH_ESCAPES])

    def test_an_unreadable_readme_is_reported(self) -> None:
        problems = verify_map.verify(self.root / "README.md")
        self.assertEqual([problem.code for problem in problems], [verify_map.READ_ERROR])

    def test_every_reason_code_is_distinct(self) -> None:
        self.assertEqual(len(set(verify_map.REASONS)), len(verify_map.REASONS))
        self.assertLessEqual(set(FAULTY.values()), set(verify_map.REASONS))


if __name__ == "__main__":
    unittest.main()
