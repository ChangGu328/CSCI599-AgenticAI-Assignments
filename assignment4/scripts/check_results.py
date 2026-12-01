#!/usr/bin/env python3
"""Run the test suite once and report, for each check of a milestone, the outcome of every test that names it.

    python3 scripts/check_results.py --milestone M3 --map <check map JSON> --report <new JSON file>

The check map is the output of scripts/check_map.py (each check with the tests that name it, as
root::id). The suite is the unittest discovery of tests/ from the assignment directory, run in this
process with the caller's environment (A4_REQUIRE_APP_PACKAGES, A4_REQUIRE_DATABASE and
A4_TEST_DATABASE_URL decide what may be skipped). The report holds the commit and whether the working
tree equals it, the interpreter, the environment flags (names and values of the A4_REQUIRE variables
only; never a URL or a secret), the suite totals and, for each check of the milestone in
planning/TEST_PLAN.md, its tagged tests with their outcomes: passed, failed, error or skipped (with the
skip reason). A check passes its offline part when it has at least one tagged test, every tagged test
passed and none was skipped. Exit status: 0 when every check of the milestone that has tagged tests
passes, 1 otherwise, 2 on a usage error. Standard library only; the report is ASCII and never
overwrites a file.
"""

from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import platform
import re
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
TEST_PLAN = ROOT / "planning" / "TEST_PLAN.md"
FLAGS = ("A4_REQUIRE_APP_PACKAGES", "A4_REQUIRE_DATABASE")
ROW = re.compile(r"^\| (T-[A-Z0-9]+-\d+|GV-\d+) \|.*\| (M\d+) \|", re.ASCII)


class Recorder(unittest.TextTestResult):
    """A text result that also keeps every test's outcome by its id."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.outcomes: dict[str, dict[str, str]] = {}

    def _keep(self, test: unittest.TestCase, outcome: str, detail: str = "") -> None:
        self.outcomes[test.id()] = {"outcome": outcome, **({"detail": detail} if detail else {})}

    def addSuccess(self, test: unittest.TestCase) -> None:  # noqa: N802 - unittest's name
        super().addSuccess(test)
        self._keep(test, "passed")

    def addFailure(self, test: unittest.TestCase, err: Any) -> None:  # noqa: N802
        super().addFailure(test, err)
        self._keep(test, "failed", str(err[1])[:300])

    def addError(self, test: unittest.TestCase, err: Any) -> None:  # noqa: N802
        super().addError(test, err)
        self._keep(test, "error", f"{err[0].__name__}: {str(err[1])[:300]}")

    def addSkip(self, test: unittest.TestCase, reason: str) -> None:  # noqa: N802
        super().addSkip(test, reason)
        self._keep(test, "skipped", reason[:300])

    def addExpectedFailure(self, test: unittest.TestCase, err: Any) -> None:  # noqa: N802
        super().addExpectedFailure(test, err)
        self._keep(test, "expected failure")

    def addUnexpectedSuccess(self, test: unittest.TestCase) -> None:  # noqa: N802
        super().addUnexpectedSuccess(test)
        self._keep(test, "unexpected success")


def milestone_checks(milestone: str, text: str) -> list[str]:
    """The check ids whose Milestone column names the milestone, in the order of the test plan."""
    return [match.group(1) for line in text.splitlines() if (match := ROW.match(line)) and match.group(2) == milestone]


def git_state() -> dict[str, Any]:
    def git(*arguments: str) -> str | None:
        try:
            done = subprocess.run(("git", "-C", str(ROOT), *arguments), capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    head = git("rev-parse", "HEAD")
    changes = git("status", "--porcelain", "--", ".")
    return {"commit": head, "tree_equals_commit": changes == "" if changes is not None else None}


def judge(checks: list[str], by_check: dict[str, list[str]], outcomes: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Per check: its tagged tests with their outcomes, and whether its offline part passed."""
    result: dict[str, Any] = {}
    for check in checks:
        tests = sorted(entry.split("::", 1)[1] for entry in by_check.get(check, []) if "::" in entry)
        rows = {test: outcomes.get(test, {"outcome": "not run"}) for test in tests}
        counts: dict[str, int] = {}
        for row in rows.values():
            counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
        result[check] = {
            "tagged_tests": len(tests),
            "counts": counts,
            "passed": bool(tests) and counts.get("passed", 0) == len(tests),
            "tests": rows,
        }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--milestone", required=True)
    parser.add_argument("--map", required=True, type=Path, help="the JSON of scripts/check_map.py --out")
    parser.add_argument("--report", required=True, type=Path)
    arguments = parser.parse_args(argv)
    if arguments.report.exists():
        parser.error("the report file exists; give a new path")
    by_check = json.loads(arguments.map.read_text(encoding="utf-8"))["by_check"]
    checks = milestone_checks(arguments.milestone, TEST_PLAN.read_text(encoding="utf-8"))
    if not checks:
        parser.error(f"no check of {arguments.milestone} in the test plan")
    started = datetime.datetime.now(datetime.UTC)
    os.chdir(ROOT)
    suite = unittest.defaultTestLoader.discover(str(TESTS), top_level_dir=str(TESTS))
    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, resultclass=Recorder, verbosity=0)
    result = runner.run(suite)
    assert isinstance(result, Recorder)
    per_check = judge(checks, by_check, result.outcomes)
    with_tests = [check for check, entry in per_check.items() if entry["tagged_tests"]]
    report = {
        "schema": "a4-check-results/1",
        "milestone": arguments.milestone,
        "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seconds": round((datetime.datetime.now(datetime.UTC) - started).total_seconds(), 1),
        **git_state(),
        "python": platform.python_version(),
        "flags": {name: os.environ.get(name, "") for name in FLAGS},
        "database_url_set": bool(os.environ.get("A4_TEST_DATABASE_URL")),
        "suite": {
            "tests_run": result.testsRun,
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": len(result.skipped),
            "successful": result.wasSuccessful(),
        },
        "checks_of_the_milestone": len(checks),
        "checks_with_tagged_tests": len(with_tests),
        "checks_without_tagged_tests": [check for check in checks if check not in with_tests],
        "checks_passed": [check for check in with_tests if per_check[check]["passed"]],
        "checks_not_passed": [check for check in with_tests if not per_check[check]["passed"]],
        "checks": per_check,
    }
    text = json.dumps(report, indent=1, sort_keys=True) + "\n"
    text.encode("ascii")
    with arguments.report.open("x", encoding="ascii") as handle:
        handle.write(text)
    print(
        f"{arguments.milestone}: {len(report['checks_passed'])} of {len(with_tests)} checks with tagged tests pass;"
        f" suite {result.testsRun} tests, {len(result.failures)} failures, {len(result.errors)} errors,"
        f" {len(result.skipped)} skipped"
    )
    return 0 if not report["checks_not_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
