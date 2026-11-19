"""Checks on the real Assignment 4 directory. Standard library only.

These run against the working tree itself, in a Git checkout or in a plain copy
of the directory, and never write to it.
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
import unittest
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))

import workflow  # noqa: E402


def workflow_kinds() -> set[str]:
    """The kinds a requirement row may carry, as the register's reading guide lists them."""
    return {"must", "must_not", "deliverable", "rubric", "hard_cap", "trap", "should", "info"}


CHECK_COLUMNS = ("ID", "Check", "Method", "Pass condition", "Milestone", "Requirements", "Plan reference")
# The first words of a Method cell, as the reading guide of the test plan lists them.
METHOD_WORDS = (
    "unit test",
    "integration test",
    "live check",
    "evaluation run",
    "attack run",
    "drill",
    "script",
    "review",
    "owner",
)


def requirement_applies() -> dict[str, str]:
    """The Applies cell of every requirement row, keyed by the requirement id."""
    text = (ASSIGNMENT_ROOT / "planning" / "REQUIREMENTS.md").read_text(encoding="ascii")
    applies: dict[str, str] = {}
    header: list[str] = []
    for cells in workflow.table_rows(text):
        if cells and cells[0] == "ID":
            header = cells
        elif cells and workflow.REQUIREMENT_ID.match(cells[0]) and "Applies" in header:
            applies[cells[0]] = cells[header.index("Applies")]
    return applies


def run_cli(*arguments: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = workflow.main(["--root", str(ASSIGNMENT_ROOT), *arguments])
    return code, out.getvalue()


class RepositoryTests(unittest.TestCase):
    def test_the_repository_check_passes(self) -> None:
        code, output = run_cli("check")
        self.assertEqual(code, 0, output)

    def test_every_decision_and_prompt_record_has_a_ledger_event(self) -> None:
        referenced = {
            entry["path"]
            for _name, event in workflow.load_events(ASSIGNMENT_ROOT)
            if event
            for entry in event.get("evidence", [])
        }
        for directory in ("decisions", "prompts"):
            for path in sorted((ASSIGNMENT_ROOT / "planning" / directory).glob("*.md")):
                relative = path.relative_to(ASSIGNMENT_ROOT).as_posix()
                with self.subTest(relative):
                    self.assertIn(relative, referenced, "record has no ledger event")

    def test_no_record_claims_a_capture_time_after_its_ledger_event(self) -> None:
        recorded: dict[str, str] = {}
        for _name, event in workflow.load_events(ASSIGNMENT_ROOT):
            if not event:
                continue
            for entry in event.get("evidence", []):
                recorded.setdefault(entry["path"], str(event["recorded_at_utc"])[:19] + "Z")
        for directory in ("decisions", "prompts"):
            for path in sorted((ASSIGNMENT_ROOT / "planning" / directory).glob("*.md")):
                relative = path.relative_to(ASSIGNMENT_ROOT).as_posix()
                captured = workflow.CAPTURED_AT.search(path.read_text(encoding="ascii"))
                with self.subTest(relative):
                    self.assertIsNotNone(captured)
                    if captured and relative in recorded:
                        self.assertLessEqual(captured.group(1), recorded[relative])

    def test_requirement_rows_are_unique_and_well_formed_and_the_stated_counts_match(self) -> None:
        # The Rubric cell holds a criterion code or "-": a row need not name a criterion.
        path = ASSIGNMENT_ROOT / "planning" / "REQUIREMENTS.md"
        self.assertTrue(path.is_file(), "planning/REQUIREMENTS.md is missing")
        seen: set[str] = set()
        rows = 0
        header: list[str] = []
        for cells in workflow.table_rows(path.read_text(encoding="ascii")):
            if cells and cells[0] == "ID":
                header = cells
                continue
            if not cells or not workflow.REQUIREMENT_ID.match(cells[0]):
                continue
            rows += 1
            with self.subTest(cells[0]):
                self.assertNotIn(cells[0], seen)
                seen.add(cells[0])
                self.assertEqual(len(cells), len(header), "row width differs from its table header")
                row = dict(zip(header, cells, strict=True))
                self.assertRegex(row["Page"], r"^\d{1,2}(, \d{1,2})*$")
                self.assertIn(row["Kind"], workflow_kinds())
                self.assertTrue(row["Clause"].startswith('"') and row["Clause"].endswith('"'), "clause is not quoted")
                self.assertIn(row["Rubric"], {"TI", "OD", "ER", "PD", "SE", "CAP", "-"})
                self.assertTrue(row["Requirement"])
                self.assertTrue(row["Applies"])
        self.assertGreater(rows, 0)
        stated = re.search(
            r"^- Rows: (\d+)\. Out of scope by decision: (\d+)\. Informational: (\d+)\.$",
            path.read_text(encoding="ascii"),
            re.MULTILINE,
        )
        self.assertIsNotNone(stated, "the register does not state its counts")
        report = workflow.trace(ASSIGNMENT_ROOT)
        if stated:
            self.assertEqual(
                (report.requirements, report.exempt, report.informational),
                tuple(int(value) for value in stated.groups()),
                "the counts stated in the register differ from the rows the tool reads",
            )
            self.assertEqual(rows, report.requirements)

    def test_check_rows_are_unique_and_well_formed_and_the_stated_counts_match(self) -> None:
        path = ASSIGNMENT_ROOT / "planning" / "TEST_PLAN.md"
        self.assertTrue(path.is_file(), "planning/TEST_PLAN.md is missing")
        text = path.read_text(encoding="ascii")
        applies = requirement_applies()
        milestones = [item.id for item in workflow.load_milestones(ASSIGNMENT_ROOT)]
        seen: set[str] = set()
        owned: dict[str, int] = dict.fromkeys(milestones, 0)
        methods: dict[str, int] = {}
        header: list[str] = []
        for cells in workflow.table_rows(text):
            if cells and cells[0] == "ID":
                header = cells
                self.assertEqual(header, list(CHECK_COLUMNS))
                continue
            if not cells or not workflow.CHECK_ID.match(cells[0]):
                continue
            with self.subTest(cells[0]):
                self.assertNotIn(cells[0], seen)
                seen.add(cells[0])
                self.assertEqual(len(cells), len(header), "row width differs from its table header")
                row = dict(zip(header, cells, strict=True))
                for column in CHECK_COLUMNS:
                    self.assertTrue(row[column], f"the {column} cell is empty")
                word = next((word for word in METHOD_WORDS if row["Method"].startswith(word)), None)
                self.assertIsNotNone(word, "the Method cell does not start with a method word")
                methods[str(word)] = methods.get(str(word), 0) + 1
                self.assertIn(row["Milestone"], milestones, "a check gates the exit of exactly one milestone")
                owned[row["Milestone"]] += 1
                cited = workflow.split_ids(row["Requirements"])
                self.assertEqual(len(cited), len(set(cited)), "a requirement is cited twice")
                for requirement in cited:
                    self.assertIn(requirement, applies, "the check cites a row that the register does not hold")
                    self.assertFalse(
                        applies[requirement].startswith("not "), f"{requirement} is out of scope by a decision"
                    )
        for milestone, count in owned.items():
            with self.subTest(milestone):
                self.assertGreater(count, 0, "a milestone without a check can never be marked complete")
        report = workflow.trace(ASSIGNMENT_ROOT)
        self.assertEqual(report.problems, ())
        self.assertEqual(report.checks, len(seen))
        applicable = report.requirements - report.exempt - report.informational
        stated = [
            f"- Checks: {len(seen)}. Applicable requirements covered: {applicable} of {applicable}.",
            "- By milestone: " + ", ".join(f"{milestone} {count}" for milestone, count in owned.items()) + ".",
            "- By method: " + ", ".join(f"{word} {methods[word]}" for word in METHOD_WORDS if word in methods) + ".",
        ]
        for line in stated:
            with self.subTest(line[:14]):
                self.assertIn(line + "\n", text, "the counts stated in the test plan differ from its rows")

    def test_the_submission_checklist_names_only_requirements_that_are_in_scope(self) -> None:
        path = ASSIGNMENT_ROOT / "planning" / "SUBMISSION_CHECKLIST.md"
        self.assertTrue(path.is_file(), "planning/SUBMISSION_CHECKLIST.md is missing")
        applies = requirement_applies()
        named = set(re.findall(r"\b[A-Z][A-Z0-9]{1,5}-\d{2,3}\b", path.read_text(encoding="ascii")))
        self.assertGreater(len(named), 20)
        for requirement in sorted(named):
            with self.subTest(requirement):
                self.assertIn(requirement, applies, "the checklist names a row that the register does not hold")
                self.assertFalse(applies[requirement].startswith("not "), "the row is out of scope by a decision")

    def test_assignment_instructions_name_only_commands_that_exist(self) -> None:
        # A command is the word after the tool name in a code span or on a command line,
        # whether the tool is written as scripts/workflow.py or as workflow.py.
        text = (ASSIGNMENT_ROOT / "AGENTS.md").read_text(encoding="ascii")
        used = set(re.findall(r"(?:`|python3 )(?:scripts/)?workflow\.py ([a-z]+)", text))
        self.assertTrue(used)
        self.assertLessEqual(used, set(workflow.COMMANDS))


if __name__ == "__main__":
    unittest.main()
