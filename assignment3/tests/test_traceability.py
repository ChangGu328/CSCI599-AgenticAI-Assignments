"""Keep the requirements, checks, and milestones of Assignment 3 mutually consistent.

The contract this test enforces:

- planning/REQUIREMENTS.md holds one or more tables with the columns
  ID | Source clause | Requirement | Kind | Checks | Milestone. A requirement ID is
  PREFIX-NN with a prefix from PREFIXES.
- planning/TEST_PLAN.md holds one or more tables with the columns
  Check | Verifies | Method | Pass criterion | Mode | Milestone. A check ID is
  T-PREFIX-NN, or GT-NN for a grader task.
- Every requirement row names at least one defined check and at least one milestone
  from M0 to M10. Every T- check is named by at least one requirement. A GT- grader
  task needs no requirement.
- Every ID is written out. A range such as "T-SEC-01 to T-SEC-03" is rejected,
  because the parser would read only its two ends.

Nothing is skipped: a missing or malformed planning file fails with a message that
names the file.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLANNING = ROOT / "planning"

PREFIXES = (
    "ROUTE",
    "PRO",
    "SEC",
    "SKILL",
    "MEM",
    "DOC",
    "ADV",
    "DEP",
    "REL",
    "SUB",
    "VID",
    "INT",
)
MILESTONES = tuple(f"M{number}" for number in range(11))
REQUIREMENT_COLUMNS = ("ID", "Source clause", "Requirement", "Kind", "Checks", "Milestone")
CHECK_COLUMNS = ("Check", "Verifies", "Method", "Pass criterion", "Mode", "Milestone")

_PREFIX = "(?:" + "|".join(PREFIXES) + ")"
REQUIREMENT_ID = re.compile(_PREFIX + r"-[0-9]{2}")
CHECK_ID = re.compile("T-" + _PREFIX + r"-[0-9]{2}")
GRADER_ID = re.compile(r"GT-[0-9]{2}")
# Anything shaped like a check reference, so that an unknown prefix is reported as
# an undefined check instead of being silently ignored.
CHECK_REFERENCE = re.compile(r"(?<![\w-])(?:GT-[0-9]+|T-[A-Z]+-[0-9]+)(?![\w-])")
MILESTONE_REFERENCE = re.compile(r"(?<![\w-])M[0-9]+(?![\w-])")
ID_RANGE = re.compile(r"[0-9]\s*(?:to|through|thru|-|\.{2,})\s*(?:T-|GT-|M[0-9])")
UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
SEPARATOR_CELL = re.compile(r":?-{3,}:?")


def read_planning(name: str) -> str:
    """Return a planning file's text, or fail with a message that names the file."""
    path = PLANNING / name
    if not path.is_file():
        raise AssertionError(
            f"Missing planning file: planning/{name}. The traceability check cannot "
            "run without it and does not skip; create the file before relying on "
            "this test."
        )
    return path.read_text(encoding="utf-8")


def cells_of(line: str) -> list[str]:
    """Split one Markdown table line into stripped cells; an escaped pipe is text."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [cell.strip() for cell in UNESCAPED_PIPE.split(body)]


def table_rows(text: str, columns: tuple[str, ...], source: str) -> list[list[str]]:
    """Return the body rows of every table in the text whose header is `columns`."""
    wanted = [column.lower() for column in columns]
    rows: list[list[str]] = []
    found = False
    inside = False
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.lstrip().startswith("|"):
            inside = False
            continue
        cells = cells_of(line)
        if [cell.lower() for cell in cells] == wanted:
            found = inside = True
            continue
        if not inside or all(SEPARATOR_CELL.fullmatch(cell) for cell in cells):
            continue
        if len(cells) != len(columns):
            raise AssertionError(
                f"{source} line {number}: expected {len(columns)} cells "
                f"({' | '.join(columns)}), found {len(cells)}."
            )
        rows.append(cells)
    if not found:
        raise AssertionError(f"{source}: no table with the columns {' | '.join(columns)}.")
    return rows


def plain_id(cell: str) -> str:
    """Drop Markdown emphasis and code marks around an ID cell."""
    return cell.strip("`* ")


def parse_requirements(text: str, source: str = "planning/REQUIREMENTS.md") -> dict[str, list[str]]:
    """Map each requirement ID to its row cells; reject bad or duplicate IDs."""
    result: dict[str, list[str]] = {}
    for cells in table_rows(text, REQUIREMENT_COLUMNS, source):
        identifier = plain_id(cells[0])
        if not REQUIREMENT_ID.fullmatch(identifier):
            raise AssertionError(
                f"{source}: '{identifier}' is not a requirement ID. Use PREFIX-NN with "
                f"a prefix from {', '.join(PREFIXES)}."
            )
        if identifier in result:
            raise AssertionError(f"{source}: duplicate requirement ID {identifier}.")
        result[identifier] = cells
    return result


def parse_checks(text: str, source: str = "planning/TEST_PLAN.md") -> dict[str, list[str]]:
    """Map each check or grader-task ID to its row cells; reject bad or duplicate IDs."""
    result: dict[str, list[str]] = {}
    for cells in table_rows(text, CHECK_COLUMNS, source):
        identifier = plain_id(cells[0])
        if not (CHECK_ID.fullmatch(identifier) or GRADER_ID.fullmatch(identifier)):
            raise AssertionError(
                f"{source}: '{identifier}' is not a check ID. Use T-PREFIX-NN with a "
                f"prefix from {', '.join(PREFIXES)}, or GT-NN for a grader task."
            )
        if identifier in result:
            raise AssertionError(f"{source}: duplicate check ID {identifier}.")
        result[identifier] = cells
    return result


def check_references(cell: str) -> set[str]:
    return set(CHECK_REFERENCE.findall(cell))


def milestone_references(cell: str) -> set[str]:
    return set(MILESTONE_REFERENCE.findall(cell))


def requirements() -> dict[str, list[str]]:
    return parse_requirements(read_planning("REQUIREMENTS.md"))


def checks() -> dict[str, list[str]]:
    return parse_checks(read_planning("TEST_PLAN.md"))


def defined_milestones() -> set[str]:
    try:
        definitions = json.loads(read_planning("milestones.json"))
    except json.JSONDecodeError as error:
        raise AssertionError("planning/milestones.json is not valid JSON.") from error
    if not isinstance(definitions, list) or not all(
        isinstance(item, dict) and isinstance(item.get("id"), str) for item in definitions
    ):
        raise AssertionError("planning/milestones.json must be a list of objects with an id.")
    return {item["id"] for item in definitions}


class TraceabilityTest(unittest.TestCase):
    def test_the_planning_files_exist(self) -> None:
        missing = [
            f"planning/{name}"
            for name in ("REQUIREMENTS.md", "TEST_PLAN.md", "milestones.json")
            if not (PLANNING / name).is_file()
        ]
        self.assertEqual(missing, [], "Traceability needs these planning files.")

    def test_every_requirement_row_is_complete(self) -> None:
        reqs = requirements()
        self.assertTrue(reqs, "planning/REQUIREMENTS.md defines no requirement.")
        for identifier, cells in reqs.items():
            for column, cell in zip(REQUIREMENT_COLUMNS, cells, strict=True):
                with self.subTest(requirement=identifier, column=column):
                    self.assertTrue(cell, "Empty cell.")

    def test_every_requirement_names_a_defined_check(self) -> None:
        defined = checks()
        for identifier, cells in requirements().items():
            named = check_references(cells[4])
            with self.subTest(requirement=identifier):
                self.assertIsNone(ID_RANGE.search(cells[4]), "Write every check ID out; no ranges.")
                self.assertTrue(named, "The Checks column names no check.")
                self.assertEqual(sorted(named - defined.keys()), [], "Undefined check.")

    def test_every_requirement_names_a_known_milestone(self) -> None:
        known = defined_milestones()
        for identifier, cells in requirements().items():
            named = milestone_references(cells[5])
            with self.subTest(requirement=identifier):
                self.assertIsNone(
                    ID_RANGE.search(cells[5]), "Write every milestone out; no ranges."
                )
                self.assertTrue(named, "The Milestone column names no milestone M0 to M10.")
                self.assertEqual(sorted(named - set(MILESTONES)), [], "Outside M0 to M10.")
                self.assertEqual(sorted(named - known), [], "Not in planning/milestones.json.")

    def test_every_check_is_named_by_a_requirement_or_is_a_grader_task(self) -> None:
        referenced: set[str] = set()
        for cells in requirements().values():
            referenced |= check_references(cells[4])
        unused = sorted(
            identifier
            for identifier in checks()
            if identifier not in referenced and not GRADER_ID.fullmatch(identifier)
        )
        self.assertEqual(unused, [], "Checks that no requirement names.")

    def test_every_check_row_is_complete_and_scheduled(self) -> None:
        known = defined_milestones()
        defined = checks()
        self.assertTrue(defined, "planning/TEST_PLAN.md defines no check.")
        for identifier, cells in defined.items():
            for column, cell in zip(CHECK_COLUMNS, cells, strict=True):
                with self.subTest(check=identifier, column=column):
                    self.assertTrue(cell, "Empty cell.")
            named = milestone_references(cells[5])
            with self.subTest(check=identifier):
                self.assertIsNone(
                    ID_RANGE.search(cells[5]), "Write every milestone out; no ranges."
                )
                self.assertTrue(named, "The Milestone column names no milestone M0 to M10.")
                self.assertEqual(sorted(named - set(MILESTONES)), [], "Outside M0 to M10.")
                self.assertEqual(sorted(named - known), [], "Not in planning/milestones.json.")

    def test_milestone_definitions_stay_within_m0_to_m10(self) -> None:
        known = defined_milestones()
        self.assertTrue(known, "planning/milestones.json defines no milestone.")
        self.assertEqual(sorted(known - set(MILESTONES)), [], "Outside M0 to M10.")


class ParserTest(unittest.TestCase):
    """The parsing helpers, on inline text; these need no planning file."""

    REQUIREMENTS = "\n".join(
        [
            "Intro text | with a pipe that is not a table.",
            "",
            "| ID | Source clause | Requirement | Kind | Checks | Milestone |",
            "| --- | --- | --- | :---: | --- | --- |",
            "| ROUTE-01 | 3.1 | Route a \\| b | Must | T-ROUTE-01, GT-01 | M2 |",
            "| `SEC-02` | 5 | Reject it | Trap | T-SEC-04 (see T-XX-01) | M1, M10 |",
            "",
            "| Term | Meaning |",
            "| --- | --- |",
            "| SEC-99 | Not a requirement row |",
        ]
    )
    CHECKS = "\n".join(
        [
            "| Check | Verifies | Method | Pass criterion | Mode | Milestone |",
            "|---|---|---|---|---|---|",
            "| T-ROUTE-01 | ROUTE-01 | Unit | Exits 0 | Offline | M2 |",
            "| GT-01 | Grader task | Manual | Answer shown | Live | M10 |",
        ]
    )

    def test_requirement_rows_are_read_from_matching_tables_only(self) -> None:
        reqs = parse_requirements(self.REQUIREMENTS, "inline")
        self.assertEqual(list(reqs), ["ROUTE-01", "SEC-02"])
        self.assertEqual(reqs["ROUTE-01"][2], "Route a \\| b")
        self.assertEqual(check_references(reqs["ROUTE-01"][4]), {"T-ROUTE-01", "GT-01"})
        self.assertEqual(check_references(reqs["SEC-02"][4]), {"T-SEC-04", "T-XX-01"})
        self.assertEqual(milestone_references(reqs["SEC-02"][5]), {"M1", "M10"})

    def test_check_rows_include_grader_tasks(self) -> None:
        self.assertEqual(list(parse_checks(self.CHECKS, "inline")), ["T-ROUTE-01", "GT-01"])

    def test_a_check_id_tail_is_not_read_as_a_milestone_or_requirement(self) -> None:
        self.assertEqual(milestone_references("T-MEM-01 runs in M3."), {"M3"})
        self.assertIsNone(REQUIREMENT_ID.fullmatch("T-SEC-04"))
        self.assertIsNone(CHECK_ID.fullmatch("T-XX-01"))
        self.assertIsNone(REQUIREMENT_ID.fullmatch("SEC-4"))
        self.assertIsNone(REQUIREMENT_ID.fullmatch("SEC-004"))
        for prefix in PREFIXES:
            self.assertIsNotNone(REQUIREMENT_ID.fullmatch(f"{prefix}-01"))
            self.assertIsNotNone(CHECK_ID.fullmatch(f"T-{prefix}-01"))

    def test_ranges_are_detected(self) -> None:
        for text in ("T-SEC-01 to T-SEC-03", "M1-M3", "M1 through M3", "GT-01..GT-05"):
            with self.subTest(text=text):
                self.assertIsNotNone(ID_RANGE.search(text))
        for text in ("T-SEC-01, T-SEC-03", "M1, M3", "T-SEC-01 and GT-02"):
            with self.subTest(text=text):
                self.assertIsNone(ID_RANGE.search(text))

    def test_malformed_tables_fail_with_the_source_name(self) -> None:
        header = "| " + " | ".join(REQUIREMENT_COLUMNS) + " |\n|---|---|---|---|---|---|\n"
        cases = {
            "no table": "No table here.\n",
            "short row": header + "| SEC-01 | 5 | Text | Must | T-SEC-01 |\n",
            "unknown prefix": header + "| UI-01 | 5 | Text | Must | T-SEC-01 | M1 |\n",
            "duplicate": header + "| SEC-01 | 5 | A | Must | T-SEC-01 | M1 |\n" * 2,
        }
        for label, text in cases.items():
            with self.subTest(case=label), self.assertRaisesRegex(AssertionError, "^inline"):
                parse_requirements(text, "inline")
        with self.assertRaisesRegex(AssertionError, "^inline"):
            parse_checks(self.CHECKS.replace("GT-01", "CHECK-1"), "inline")

    def test_a_missing_planning_file_fails_and_names_the_file(self) -> None:
        with self.assertRaisesRegex(AssertionError, "planning/no-such-file.md"):
            read_planning("no-such-file.md")


if __name__ == "__main__":
    unittest.main()
