"""Keep the rubric, requirements, checks, and milestones mutually consistent.

Every requirement must name at least one defined check and a known milestone.
Every defined check must serve a requirement and be scheduled as an exit check in
the milestones that the test plan assigns to it.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLANNING = ROOT / "planning"

REQUIREMENT_ID = re.compile(r"^[A-Z]+-\d{2}$")
CHECK_ID = re.compile(r"\bT-[A-Z]+-\d{2}\b")
GRADER_ID = re.compile(r"^GT-\d{2}$")
MILESTONE_ID = re.compile(r"\bM\d+\b")
CHECK_RANGE = re.compile(r"\b(T-[A-Z]+-)(\d{2}) to (T-[A-Z]+-)(\d{2})\b")
REQUIREMENT_RANGE = re.compile(r"\b([A-Z]+-)(\d{2}) to ([A-Z]+-)(\d{2})\b")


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
        scheduled: dict[str, set[str]] = {}
        for milestone, body in sections.items():
            for check in exit_checks(body):
                scheduled.setdefault(check, set()).add(milestone)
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
            found = re.search(r"^- Requirements:(.*?)(?=^- |\Z)", body, re.MULTILINE | re.DOTALL)
            if not found:
                continue
            listed = set(re.findall(r"\b[A-Z]+-\d{2}\b", found.group(1)))
            with self.subTest(milestone=milestone):
                self.assertFalse(listed - reqs.keys(), "Unknown requirement ID.")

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
