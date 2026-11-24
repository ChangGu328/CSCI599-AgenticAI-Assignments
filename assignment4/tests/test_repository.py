"""Checks on the real Assignment 4 directory. Standard library only.

These run against the working tree itself, in a Git checkout or in a plain copy
of the directory, and never write to it. SimulatedA2ACutTests runs the same
checks again on a temporary copy in which a fixture decision record cuts the
gated A2A feature, to show that the documented cut procedure keeps them green.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import json
import re
import shutil
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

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
REGISTER_COUNTS = re.compile(
    r"^- Rows: (\d+)\. Out of scope by decision: (\d+)\. Informational: (\d+)\.$", re.MULTILINE
)
PLAN_COUNTS = re.compile(r"^- Checks: (\d+)\. Applicable requirements covered: (\d+) of (\d+)\.$", re.MULTILINE)
# A long option as an instruction writes it; "--" alone, which ends the options of run, is none.
OPTION = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")


def parser_options(parser: argparse.ArgumentParser) -> set[str]:
    """Every option string of the parser and of each command it has."""
    options: set[str] = set()
    for action in parser._actions:
        options.update(action.option_strings)
        if isinstance(action, argparse._SubParsersAction):
            for command in action.choices.values():
                options |= parser_options(command)
    return options


def requirement_applies(root: Path) -> dict[str, str]:
    """The Applies cell of every requirement row, keyed by the requirement id."""
    text = (root / "planning" / "REQUIREMENTS.md").read_text(encoding="ascii")
    applies: dict[str, str] = {}
    header: list[str] = []
    for cells in workflow.table_rows(text):
        if cells and cells[0] == "ID":
            header = cells
        elif cells and workflow.REQUIREMENT_ID.fullmatch(cells[0]) and "Applies" in header:
            applies[cells[0]] = cells[header.index("Applies")]
    return applies


def run_cli(root: Path, *arguments: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = workflow.main(["--root", str(root), *arguments])
    return code, out.getvalue()


class RepositoryTests(unittest.TestCase):
    root: ClassVar[Path] = ASSIGNMENT_ROOT

    def test_the_repository_check_passes(self) -> None:
        code, output = run_cli(self.root, "check")
        self.assertEqual(code, 0, output)

    def test_the_project_table_declares_the_dependency_groups_and_the_lock_file_exists(self) -> None:
        """The part of the check that needs no uv: whether the lock matches is `uv lock --check`'s answer.

        Checks: T-GATE-05
        """
        with (self.root / "pyproject.toml").open("rb") as handle:
            groups = tomllib.load(handle).get("dependency-groups", {})
        for group in ("dev", "spike", "world"):
            with self.subTest(group):
                self.assertIsInstance(groups.get(group), list, f"pyproject.toml declares no group {group}")
                self.assertTrue(groups[group], f"the group {group} names no package")
        self.assertTrue((self.root / "uv.lock").is_file(), "uv.lock is missing")

    def test_every_decision_and_prompt_record_has_a_ledger_event(self) -> None:
        # A record is pinned by an event of its own kind, and only by such events. A pin that a
        # withdrawal released no longer counts: the corrected record is recorded again.
        withdrawn = workflow.withdrawn_pins(self.root)
        kinds: dict[str, set[str]] = {}
        for name, event in workflow.load_events(self.root):
            if not event:
                continue
            for entry in event.get("evidence", []):
                if (name.removesuffix(".json"), entry["path"], entry["sha256"]) not in withdrawn:
                    kinds.setdefault(entry["path"], set()).add(str(event.get("kind")))
        for directory, kind in (("decisions", "decision"), ("prompts", "prompt")):
            for path in sorted((self.root / "planning" / directory).glob("*.md")):
                relative = path.relative_to(self.root).as_posix()
                with self.subTest(relative):
                    pinned_by = kinds.get(relative)
                    self.assertIsNotNone(pinned_by, "record has no ledger event")
                    self.assertEqual(pinned_by, {kind}, f"a {kind} record is pinned by {kind} events only")

    def test_no_record_claims_a_capture_time_after_its_ledger_event(self) -> None:
        recorded: dict[str, str] = {}
        for _name, event in workflow.load_events(self.root):
            if not event:
                continue
            for entry in event.get("evidence", []):
                recorded.setdefault(entry["path"], str(event["recorded_at_utc"])[:19] + "Z")
        for directory in ("decisions", "prompts"):
            for path in sorted((self.root / "planning" / directory).glob("*.md")):
                relative = path.relative_to(self.root).as_posix()
                captured = workflow.CAPTURED_AT.search(path.read_text(encoding="ascii"))
                with self.subTest(relative):
                    self.assertIsNotNone(captured)
                    if captured and relative in recorded:
                        self.assertLessEqual(captured.group(1), recorded[relative])

    def test_requirement_rows_are_unique_and_well_formed_and_the_stated_counts_match(self) -> None:
        # The Rubric cell holds a criterion code or "-": a row need not name a criterion.
        path = self.root / "planning" / "REQUIREMENTS.md"
        self.assertTrue(path.is_file(), "planning/REQUIREMENTS.md is missing")
        seen: set[str] = set()
        rows = 0
        header: list[str] = []
        for cells in workflow.table_rows(path.read_text(encoding="ascii")):
            if cells and cells[0] == "ID":
                header = cells
                continue
            if not cells or not workflow.REQUIREMENT_ID.fullmatch(cells[0]):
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
        stated = REGISTER_COUNTS.search(path.read_text(encoding="ascii"))
        self.assertIsNotNone(stated, "the register does not state its counts")
        report = workflow.trace(self.root)
        if stated:
            self.assertEqual(
                (report.requirements, report.exempt, report.informational),
                tuple(int(value) for value in stated.groups()),
                "the counts stated in the register differ from the rows the tool reads",
            )
            self.assertEqual(rows, report.requirements)

    def test_check_rows_are_unique_and_well_formed_and_the_stated_counts_match(self) -> None:
        path = self.root / "planning" / "TEST_PLAN.md"
        self.assertTrue(path.is_file(), "planning/TEST_PLAN.md is missing")
        text = path.read_text(encoding="ascii")
        applies = requirement_applies(self.root)
        milestones = [item.id for item in workflow.load_milestones(self.root)]
        report = workflow.trace(self.root)
        # A check whose every cited requirement is out of scope by an accepted decision record
        # is retired: it stays in the plan, citing those rows, and its milestone waives it.
        retired = dict(report.retired)
        seen: set[str] = set()
        owned: dict[str, int] = dict.fromkeys(milestones, 0)
        methods: dict[str, int] = {}
        header: list[str] = []
        for cells in workflow.table_rows(text):
            if cells and cells[0] == "ID":
                header = cells
                self.assertEqual(header, list(CHECK_COLUMNS))
                continue
            if not cells or not workflow.CHECK_ID.fullmatch(cells[0]):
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
                    if cells[0] not in retired:
                        self.assertFalse(
                            applies[requirement].startswith("not "), f"{requirement} is out of scope by a decision"
                        )
        for milestone, count in owned.items():
            with self.subTest(milestone):
                self.assertGreater(count, 0, "a milestone without a check can never be marked complete")
        self.assertEqual(report.problems, ())
        self.assertEqual(report.checks, len(seen))
        self.assertLessEqual(set(retired), seen)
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
        path = self.root / "planning" / "SUBMISSION_CHECKLIST.md"
        self.assertTrue(path.is_file(), "planning/SUBMISSION_CHECKLIST.md is missing")
        applies = requirement_applies(self.root)
        named = set(re.findall(r"\b[A-Z][A-Z0-9]{1,5}-\d{2,3}\b", path.read_text(encoding="ascii")))
        self.assertGreater(len(named), 20)
        for requirement in sorted(named):
            with self.subTest(requirement):
                self.assertIn(requirement, applies, "the checklist names a row that the register does not hold")
                self.assertFalse(applies[requirement].startswith("not "), "the row is out of scope by a decision")

    def test_assignment_instructions_name_only_commands_that_exist(self) -> None:
        # A command is the word after the tool name in a code span or on a command line,
        # whether the tool is written as scripts/workflow.py or as workflow.py. Every option
        # written on a line that names the tool is an option of the tool or of one of its commands.
        text = (self.root / "AGENTS.md").read_text(encoding="ascii")
        used = set(re.findall(r"(?:`|python3 )(?:scripts/)?workflow\.py ([a-z]+)", text))
        self.assertTrue(used)
        self.assertLessEqual(used, set(workflow.COMMANDS))
        lines = [line for line in text.splitlines() if "workflow.py" in line]
        written = {option for line in lines for option in OPTION.findall(line)}
        self.assertTrue(written)
        self.assertLessEqual(written, parser_options(workflow.build_parser()), "AGENTS.md names an unknown option")

    def test_git_ignores_the_temporary_file_of_an_interrupted_write(self) -> None:
        # A broad add must not commit one; the check names it in every directory it searches (tests/test_workflow.py).
        rules = (self.root / ".gitignore").read_text(encoding="ascii").splitlines()
        self.assertIn(f"*{workflow.PARTIAL_SUFFIX}", rules)

    def test_git_never_converts_the_line_endings_of_planning_files(self) -> None:
        # Pinned evidence and the status page are compared byte for byte; a checkout with
        # core.autocrlf would otherwise rewrite them (tests/test_workflow.py clones one).
        attributes = (self.root / ".gitattributes").read_text(encoding="ascii").splitlines()
        self.assertIn("planning/** -text", attributes)


# The cut of the gated A2A feature, as the procedure settles it: the register rows
# of the feature become "not selected (ADR NNNN)", every check row stays, a check
# that cites only those rows is retired, and a check that also cites a row still in
# scope keeps its in-scope citations only.
CUT_FEATURE = "A2A-"
FIXTURE_DECISION = """# ADR {number}: Test Fixture That Cuts the Gated A2A Feature

- Captured at (UTC): {captured}
- Status: accepted. Test fixture: written by tests/test_repository.py into a
  temporary copy only; it never exists in the repository.
- Milestone: M7
- Source: test fixture

## Context

The gated fifth feature fails its gate in this simulation.

## Decision

The A2A feature leaves the claim list. Its register rows are not selected.

## Alternatives

None; this record exists only to exercise the cut procedure.

## Consequences

- Grading risk: none; a fixture.
- Technical risk: none; a fixture.
"""


def replace_cell(line: str, column: int, value: str) -> str:
    """The table row with one cell replaced; escaped pipes inside cells are kept."""
    cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip()[1:-1])]
    cells[column] = value
    return "| " + " | ".join(cells) + " |"


def rewrite_rows(path: Path, change: Callable[[str, list[str], list[str]], str]) -> None:
    """Pass every table row of a planning file with its table header to change, which returns the new line."""
    lines: list[str] = []
    header: list[str] = []
    for line in path.read_text(encoding="ascii").splitlines():
        rows = workflow.table_rows(line)
        if rows and rows[0][0] == "ID":
            header = rows[0]
        elif rows:
            line = change(line, rows[0], header)
        lines.append(line)
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def cut_feature(root: Path, number: str) -> None:
    """Apply the cut of the A2A feature to the planning files below root, under decision record number."""
    cut = {requirement for requirement in requirement_applies(root) if requirement.startswith(CUT_FEATURE)}

    def unselect(line: str, cells: list[str], header: list[str]) -> str:
        if cells[0] not in cut:
            return line
        return replace_cell(line, header.index("Applies"), f"not selected (ADR {number})")

    def keep_in_scope(line: str, cells: list[str], header: list[str]) -> str:
        if not workflow.CHECK_ID.fullmatch(cells[0]):
            return line
        column = header.index("Requirements")
        cited = workflow.split_ids(cells[column])
        kept = [requirement for requirement in cited if requirement not in cut]
        return replace_cell(line, column, ", ".join(kept)) if kept and len(kept) < len(cited) else line

    register_path = root / "planning" / "REQUIREMENTS.md"
    plan_path = root / "planning" / "TEST_PLAN.md"
    rewrite_rows(register_path, unselect)
    rewrite_rows(plan_path, keep_in_scope)
    report = workflow.trace(root)
    applicable = report.requirements - report.exempt - report.informational
    counts = (
        f"- Rows: {report.requirements}. Out of scope by decision: {report.exempt}. "
        f"Informational: {report.informational}."
    )
    register_path.write_text(REGISTER_COUNTS.sub(counts, register_path.read_text(encoding="ascii")), encoding="ascii")
    checks = f"- Checks: {report.checks}. Applicable requirements covered: {applicable} of {applicable}."
    plan_path.write_text(PLAN_COUNTS.sub(checks, plan_path.read_text(encoding="ascii")), encoding="ascii")


class SimulatedA2ACutTests(RepositoryTests):
    """The repository checks, run on a copy of the assignment in which a fixture decision cuts A2A."""

    workspace: ClassVar[tempfile.TemporaryDirectory[str]]
    decision: ClassVar[str]
    only_cut_rows: ClassVar[set[str]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.workspace = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.workspace.cleanup)
        copy = Path(cls.workspace.name).resolve() / "assignment4"
        # The copy holds exactly the files that the check of the real directory judges.
        for relative in workflow.working_tree(ASSIGNMENT_ROOT).files:
            target = copy / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ASSIGNMENT_ROOT / relative, target)
        cls.root = copy
        if not any(requirement.startswith(CUT_FEATURE) for requirement in requirement_applies(copy)):
            raise AssertionError("the register holds no row of the feature that the simulation cuts")
        plan = (copy / "planning" / "TEST_PLAN.md").read_text(encoding="ascii")
        cls.only_cut_rows = set()
        for cells in workflow.table_rows(plan):
            if workflow.CHECK_ID.fullmatch(cells[0]) and len(cells) == len(CHECK_COLUMNS):
                cited = workflow.split_ids(cells[CHECK_COLUMNS.index("Requirements")])
                if cited and all(requirement.startswith(CUT_FEATURE) for requirement in cited):
                    cls.only_cut_rows.add(cells[0])
        decisions = (copy / "planning" / "decisions").glob("[0-9][0-9][0-9][0-9]-*.md")
        cls.decision = f"{max(int(path.name[:4]) for path in decisions) + 1:04d}"
        # The fixture is recorded after every event of the real ledger, at a whole second.
        latest = max(path.name[: workflow.STAMP_LENGTH] for path in (copy / "planning" / "events").glob("*.json"))
        moment = dt.datetime.strptime(latest, workflow.STAMP_FORMAT).replace(microsecond=0, tzinfo=dt.UTC)
        moment += dt.timedelta(seconds=1)
        name = f"{cls.decision}-fixture-cut-of-the-a2a-feature.md"
        record = copy / "planning" / "decisions" / name
        captured = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
        record.write_text(FIXTURE_DECISION.format(number=cls.decision, captured=captured), encoding="ascii")
        index = copy / "planning" / "README.md"
        index.write_text(index.read_text(encoding="ascii") + f"\n- Test fixture: decisions/{name}\n", encoding="ascii")
        workflow.append_event(copy, "decision", "Test fixture: cut of the A2A feature", [str(record)], now=moment)
        cut_feature(copy, cls.decision)

    def test_trace_lists_the_checks_that_cite_only_cut_rows_as_retired(self) -> None:
        report = workflow.trace(self.root)
        self.assertTrue(report.passed, report.problems)
        self.assertGreater(len(self.only_cut_rows), 0)
        self.assertEqual(dict(report.retired), dict.fromkeys(sorted(self.only_cut_rows), (self.decision,)))
        code, output = run_cli(self.root, "trace")
        self.assertEqual(code, 0, output)
        self.assertIn(f"checks: {report.checks} ({len(self.only_cut_rows)} retired by decision)\n", output)
        for identifier in sorted(self.only_cut_rows):
            reason = f"every requirement it cites is out of scope by ADR {self.decision}"
            self.assertIn(f"RETIRED {identifier}: {reason}", output)
        self.assertIn("traceability: complete\n", output)

    def test_no_check_row_was_deleted_and_no_retired_check_lost_a_citation(self) -> None:
        original = (ASSIGNMENT_ROOT / "planning" / "TEST_PLAN.md").read_text(encoding="ascii")
        simulated = (self.root / "planning" / "TEST_PLAN.md").read_text(encoding="ascii")
        ids = [
            [cells[0] for cells in workflow.table_rows(text) if workflow.CHECK_ID.fullmatch(cells[0])]
            for text in (original, simulated)
        ]
        self.assertEqual(ids[0], ids[1])
        rows = {cells[0]: cells for cells in workflow.table_rows(original) if workflow.CHECK_ID.fullmatch(cells[0])}
        for cells in workflow.table_rows(simulated):
            if cells[0] in self.only_cut_rows:
                self.assertEqual(cells, rows[cells[0]])

    def test_a_milestone_that_owns_retired_checks_closes_with_them_waived(self) -> None:
        owned = workflow.plan_checks(self.root)
        retired = dict(workflow.trace(self.root).retired)
        milestone = max(owned, key=lambda item: len(owned[item] & set(retired)))
        self.assertTrue(owned[milestone] & set(retired))
        run = self.root / "planning" / "evidence" / "fixture-run.json"
        run.write_text('{"fixture": true}\n', encoding="ascii")
        entry = {"path": run.relative_to(self.root).as_posix(), "sha256": workflow.sha256_file(run)}
        checks = [
            {"id": item, "status": "waived", "decision": f"ADR {self.decision}"}
            if item in retired
            else {"id": item, "status": "pass", "evidence": [entry]}
            for item in sorted(owned[milestone])
        ]
        report = self.root / "planning" / "evidence" / "fixture-acceptance.json"
        document = {"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": milestone, "checks": checks}
        report.write_text(json.dumps(document) + "\n", encoding="ascii")
        try:
            problems = workflow.acceptance_problems(self.root, milestone, report.relative_to(self.root).as_posix())
            self.assertEqual(problems, [])
        finally:
            report.unlink()
            run.unlink()


if __name__ == "__main__":
    unittest.main()
