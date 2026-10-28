"""Keep the rubric, requirements, checks, and milestones mutually consistent.

Every requirement must name at least one defined check and a known milestone.
Every defined check must serve a requirement and be scheduled as an exit check in
the milestones that the test plan assigns to it. A requirement row may name a
milestone only where one of its checks is an exit check, and its milestones must
equal the milestones whose MILESTONES.md "Requirements" list names it. An ID range
("X-01 to X-03") is written on one line, and only MILESTONES.md uses ranges.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLANNING = ROOT / "planning"

REQUIREMENT_ID = re.compile(r"^[A-Z]+-\d{2}$")
# A requirement named in a milestone's Requirements list. The lookbehind keeps the
# tail of a check ID (SEC-04 in T-SEC-04) from being read as a requirement.
REQUIREMENT_REF = re.compile(r"(?<![\w-])[A-Z]+-\d{2}\b")
CHECK_ID = re.compile(r"\bT-[A-Z]+-\d{2}\b")
GRADER_ID = re.compile(r"^GT-\d{2}$")
MILESTONE_ID = re.compile(r"\bM\d+\b")
# The range patterns accept any whitespace around "to", a line break included, so a
# wrapped range is still expanded; test_id_ranges_are_written_on_one_line rejects it.
CHECK_RANGE = re.compile(r"\b(T-[A-Z]+-)(\d{2})\s+to\s+(T-[A-Z]+-)(\d{2})\b")
REQUIREMENT_RANGE = re.compile(r"\b([A-Z]+-)(\d{2})\s+to\s+([A-Z]+-)(\d{2})\b")
RANGE_START = re.compile(r"\b(?:T-)?[A-Z]+-\d{2}\s+to\b")
ONE_LINE_RANGE = re.compile(r"((?:T-)?[A-Z]+-)\d{2} to \1\d{2}\b")
REQUIREMENTS_LIST = re.compile(r"^- Requirements:(.*?)(?=^- |\Z)", re.MULTILINE | re.DOTALL)


def table_rows(text: str) -> list[list[str]]:
    """Return the cells of Markdown table body rows, skipping separator rows."""
    rows = []
    for line in text.splitlines():
        if not line.startswith("|") or set(line) <= {"|", "-", " ", ":"}:
            continue
        rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows


def expand_ranges(text: str, pattern: re.Pattern[str]) -> str:
    """Rewrite 'X-01 to X-03' as 'X-01 X-02 X-03' so plain ID matching works."""

    def replace(match: re.Match[str]) -> str:
        prefix, start, end_prefix, end = match.groups()
        if prefix != end_prefix or int(end) < int(start):
            raise ValueError(f"Invalid ID range: {match.group(0)}")
        return " ".join(f"{prefix}{number:02d}" for number in range(int(start), int(end) + 1))

    return pattern.sub(replace, text)


def malformed_ranges(text: str, expanded: bool) -> list[str]:
    """Return each 'X-01 to' that the parser of this text would not read as written.

    Where ranges are expanded (MILESTONES.md), a range must read 'X-01 to X-03' on
    one line with one prefix. Elsewhere ranges are not expanded, so any is reported.
    """
    found = []
    for match in RANGE_START.finditer(text):
        if expanded and ONE_LINE_RANGE.match(text, match.start()):
            continue
        found.append(text[match.start() : match.start() + 30])
    return found


def ordered(milestones: set[str]) -> list[str]:
    return sorted(milestones, key=lambda milestone: int(milestone[1:]))


def milestone_ids() -> set[str]:
    definitions = json.loads((PLANNING / "milestones.json").read_text(encoding="utf-8"))
    return {item["id"] for item in definitions}


def requirements() -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = {}
    for cells in table_rows((PLANNING / "REQUIREMENTS.md").read_text(encoding="utf-8")):
        if not REQUIREMENT_ID.match(cells[0]):
            continue
        if cells[0] in result:
            raise AssertionError(f"Duplicate requirement ID: {cells[0]}")
        row = " ".join(cells[1:])
        result[cells[0]] = {
            "checks": set(CHECK_ID.findall(row)),
            "milestones": set(MILESTONE_ID.findall(cells[-1])),
            "all": {"All"} if cells[-1] == "All" else set(),
        }
    return result


def defined_checks() -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for cells in table_rows((PLANNING / "TEST_PLAN.md").read_text(encoding="utf-8")):
        if CHECK_ID.fullmatch(cells[0]):
            if cells[0] in result:
                raise AssertionError(f"Duplicate check ID: {cells[0]}")
            result[cells[0]] = set(MILESTONE_ID.findall(cells[-1]))
    return result


def grader_task_checks() -> dict[str, set[str]]:
    result = {}
    for cells in table_rows((PLANNING / "TEST_PLAN.md").read_text(encoding="utf-8")):
        if GRADER_ID.match(cells[0]):
            result[cells[0]] = set(CHECK_ID.findall(cells[-1]))
    return result


def milestone_sections() -> dict[str, str]:
    text = (PLANNING / "MILESTONES.md").read_text(encoding="utf-8")
    sections = {}
    for block in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        heading = block.split(None, 1)[0]
        if MILESTONE_ID.fullmatch(heading):
            body = expand_ranges(block, CHECK_RANGE)
            sections[heading] = expand_ranges(body, REQUIREMENT_RANGE)
    return sections


def exit_checks(section: str) -> set[str]:
    match = re.search(r"^- Exit checks:(.*?)(?=^- |\Z)", section, re.MULTILINE | re.DOTALL)
    return set(CHECK_ID.findall(match.group(1))) if match else set()


def requirement_list(section: str) -> set[str] | None:
    """Return the requirement IDs of a section's Requirements list, or None if absent."""
    match = REQUIREMENTS_LIST.search(section)
    return set(REQUIREMENT_REF.findall(match.group(1))) if match else None


def scheduled_milestones() -> dict[str, set[str]]:
    """Map each check to the milestones whose MILESTONES.md exit checks name it."""
    scheduled: dict[str, set[str]] = {}
    for milestone, body in milestone_sections().items():
        for check in exit_checks(body):
            scheduled.setdefault(check, set()).add(milestone)
    return scheduled


def listed_milestones() -> dict[str, set[str]]:
    """Map each requirement to the milestones whose Requirements list names it."""
    listed: dict[str, set[str]] = {}
    for milestone, body in milestone_sections().items():
        for identifier in requirement_list(body) or set():
            listed.setdefault(identifier, set()).add(milestone)
    return listed


class TraceabilityTest(unittest.TestCase):
    def test_every_requirement_has_a_defined_check_and_known_milestone(self) -> None:
        checks = defined_checks()
        known = milestone_ids()
        reqs = requirements()
        self.assertGreater(len(reqs), 50, "Requirement table appears truncated.")
        for identifier, row in reqs.items():
            with self.subTest(requirement=identifier):
                self.assertTrue(row["checks"], "Requirement names no check.")
                self.assertFalse(row["checks"] - checks.keys(), "Undefined check.")
                self.assertTrue(row["milestones"] or row["all"], "No milestone.")
                self.assertFalse(row["milestones"] - known, "Unknown milestone.")

    def test_every_check_serves_a_requirement(self) -> None:
        referenced = set().union(*(row["checks"] for row in requirements().values()))
        unused = sorted(defined_checks().keys() - referenced)
        self.assertEqual(unused, [], "Checks not referenced by any requirement.")

    def test_every_check_is_scheduled_where_the_test_plan_says(self) -> None:
        sections = milestone_sections()
        known = milestone_ids()
        self.assertEqual(set(sections), known, "MILESTONES.md sections differ from JSON.")
        scheduled = scheduled_milestones()
        checks = defined_checks()
        self.assertFalse(set(scheduled) - checks.keys(), "Exit check is not defined.")
        for check, milestones in checks.items():
            with self.subTest(check=check):
                self.assertTrue(milestones, "Check has no milestone in the test plan.")
                self.assertFalse(milestones - known, "Unknown milestone in the test plan.")
                self.assertEqual(scheduled.get(check, set()), milestones)

    def test_milestone_requirement_references_exist(self) -> None:
        reqs = requirements()
        for milestone, body in milestone_sections().items():
            listed = requirement_list(body)
            with self.subTest(milestone=milestone):
                self.assertIsNotNone(listed, "Milestone has no Requirements list.")
                self.assertTrue(listed, "Requirements list names no requirement.")
                self.assertFalse((listed or set()) - reqs.keys(), "Unknown requirement ID.")

    def test_row_milestones_are_where_its_checks_are_exit_checks(self) -> None:
        scheduled = scheduled_milestones()
        for identifier, row in requirements().items():
            if row["all"]:
                # "All" (SEC-01) is a standing rule that every milestone keeps, not a
                # set of milestones; its checks run where the test plan puts them.
                continue
            served = set().union(*(scheduled.get(check, set()) for check in row["checks"]))
            with self.subTest(requirement=identifier):
                self.assertEqual(
                    ordered(row["milestones"] - served),
                    [],
                    "The row names a milestone where none of its checks is an exit check.",
                )

    def test_row_milestones_match_the_milestone_requirement_lists(self) -> None:
        listed = listed_milestones()
        for identifier, row in requirements().items():
            named = listed.get(identifier, set())
            with self.subTest(requirement=identifier):
                self.assertTrue(named, "No MILESTONES.md Requirements list names it.")
                if row["all"]:
                    continue  # A standing rule; see the test above.
                self.assertEqual(
                    ordered(named),
                    ordered(row["milestones"]),
                    "MILESTONES.md Requirements lists (first) differ from the row's "
                    "milestone column (second).",
                )

    def test_id_ranges_are_written_on_one_line(self) -> None:
        for name, expanded in (
            ("MILESTONES.md", True),
            ("REQUIREMENTS.md", False),
            ("TEST_PLAN.md", False),
        ):
            text = (PLANNING / name).read_text(encoding="utf-8")
            with self.subTest(file=name):
                self.assertEqual(
                    malformed_ranges(text, expanded),
                    [],
                    "Write each ID range as 'X-01 to X-03' on one line (MILESTONES.md "
                    "only); a range split by a line break, or one in a file whose "
                    "parser does not expand ranges, would be read wrongly.",
                )

    def test_the_parsing_helpers_catch_a_split_range_and_a_check_id_tail(self) -> None:
        split = "- Requirements: SUB-01 to\n  SUB-03.\n"
        self.assertIn("SUB-02", expand_ranges(split, REQUIREMENT_RANGE))
        self.assertEqual(len(malformed_ranges(split, expanded=True)), 1)
        self.assertEqual(malformed_ranges("SUB-01 to SUB-03, T-UI-01 to T-UI-07.", True), [])
        self.assertEqual(len(malformed_ranges("SUB-01 to the end.", expanded=True)), 1)
        self.assertEqual(len(malformed_ranges("T-UI-01 to UI-07.", expanded=True)), 1)
        self.assertEqual(len(malformed_ranges("SUB-01 to SUB-03.", expanded=False)), 1)
        self.assertEqual(requirement_list("- Requirements: SEC-02 (T-SEC-04).\n"), {"SEC-02"})
        self.assertIsNone(requirement_list("- Exit checks: T-SEC-04.\n"))

    def test_grader_tasks_map_to_defined_checks(self) -> None:
        tasks = grader_task_checks()
        self.assertGreaterEqual(len(tasks), 10)
        checks = defined_checks()
        for task, linked in tasks.items():
            with self.subTest(task=task):
                self.assertTrue(linked)
                self.assertFalse(linked - checks.keys())


if __name__ == "__main__":
    unittest.main()
