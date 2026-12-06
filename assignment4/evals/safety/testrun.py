"""Run named tests in this process and read JUnit XML: the result sources of the guardrail scripts (T-SAFE-13, -21).

Standard library only. run_tests() loads each test id (module.Class.method relative to the test directory) with
unittest's loader, runs them in one suite with the caller's environment (A4_REQUIRE_APP_PACKAGES,
A4_REQUIRE_DATABASE and A4_TEST_DATABASE_URL decide what may be skipped) and returns each id's outcome: passed,
failed, error, skipped (with the reason) or not run. A failure of a class or module fixture (setUpClass,
setUpModule), a skip there included, is given to every requested test of that class or module. Optional hooks see
each test start and stop, which the purity scan uses to count model calls per test. read_junit() reads the outcomes
of JUnit XML files; a test case matches a requested id when its classname and name join to the id or end with
"." and the id (a report may put a prefix before every id).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import platform
import re
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from evals.safety.registry import ASSIGNMENT

TESTS = ASSIGNMENT / "tests"
FLAGS = ("A4_REQUIRE_APP_PACKAGES", "A4_REQUIRE_DATABASE", "A4_REQUIRE_WORLD_PACKAGES")
PASSED = "passed"
NOT_RUN = "not run"
# A fixture's result names its class or module: "setUpClass (module.Class)"; a module that fails to import or skips
# itself at import is a test of unittest's loader named after the module.
_FIXTURE = re.compile(
    r"^(?:(?:setUpClass|tearDownClass|setUpModule|tearDownModule) \((?P<name>[\w.]+)\)"
    r"|unittest\.loader\.(?:ModuleSkipped|_FailedTest)\.(?P<module>[\w.]+))$"
)

Outcome = dict[str, str]
Hook = Callable[[str], None]


class Recorder(unittest.TestResult):
    """A result that keeps every test's outcome by its id and calls the hooks around each test."""

    def __init__(self, on_start: Hook | None = None, on_stop: Hook | None = None) -> None:
        super().__init__()
        self.outcomes: dict[str, Outcome] = {}
        self.fixtures: dict[str, Outcome] = {}
        self._on_start = on_start
        self._on_stop = on_stop

    def _keep(self, test: unittest.TestCase, outcome: str, detail: str = "") -> None:
        entry = {"outcome": outcome, **({"detail": detail[:300]} if detail else {})}
        identifier = test.id()
        fixture = _FIXTURE.match(identifier)
        if fixture:
            self.fixtures[fixture.group("name") or fixture.group("module")] = entry
            return
        # A subtest failure counts against its test; a later success of the test does not undo it.
        if identifier in self.outcomes and self.outcomes[identifier]["outcome"] != PASSED and outcome == PASSED:
            return
        self.outcomes[identifier] = entry

    def startTest(self, test: unittest.TestCase) -> None:  # noqa: N802 - unittest's name
        super().startTest(test)
        if self._on_start is not None:
            self._on_start(test.id())

    def stopTest(self, test: unittest.TestCase) -> None:  # noqa: N802
        if self._on_stop is not None:
            self._on_stop(test.id())
        super().stopTest(test)

    def addSuccess(self, test: unittest.TestCase) -> None:  # noqa: N802
        super().addSuccess(test)
        self._keep(test, PASSED)

    def addFailure(self, test: unittest.TestCase, err: Any) -> None:  # noqa: N802
        super().addFailure(test, err)
        self._keep(test, "failed", str(err[1]))

    def addError(self, test: unittest.TestCase, err: Any) -> None:  # noqa: N802
        super().addError(test, err)
        self._keep(test, "error", f"{err[0].__name__}: {err[1]}")

    def addSkip(self, test: unittest.TestCase, reason: str) -> None:  # noqa: N802
        super().addSkip(test, reason)
        self._keep(test, "skipped", reason)

    def addSubTest(self, test: unittest.TestCase, subtest: unittest.TestCase, err: Any) -> None:  # noqa: N802
        super().addSubTest(test, subtest, err)
        if err is not None:
            failed = issubclass(err[0], test.failureException)
            self._keep(test, "failed" if failed else "error", f"{subtest.id()}: {err[1]}")

    def addExpectedFailure(self, test: unittest.TestCase, err: Any) -> None:  # noqa: N802
        super().addExpectedFailure(test, err)
        self._keep(test, "expected failure")

    def addUnexpectedSuccess(self, test: unittest.TestCase) -> None:  # noqa: N802
        super().addUnexpectedSuccess(test)
        self._keep(test, "unexpected success")


@contextlib.contextmanager
def inside_tests(tests_dir: Path) -> Iterator[None]:
    """The test directory first on the import path and the assignment as the working directory, as discovery has."""
    added = str(tests_dir) not in sys.path
    if added:
        sys.path.insert(0, str(tests_dir))
    previous = Path.cwd()
    os.chdir(ASSIGNMENT)
    try:
        yield
    finally:
        os.chdir(previous)
        if added and str(tests_dir) in sys.path:
            sys.path.remove(str(tests_dir))


def run_tests(
    ids: Sequence[str], *, tests_dir: Path = TESTS, on_start: Hook | None = None, on_stop: Hook | None = None
) -> dict[str, Outcome]:
    """The outcome of each test id, run in this process in one suite; output is captured, not printed."""
    wanted = list(dict.fromkeys(ids))
    recorder = Recorder(on_start, on_stop)
    loading: dict[str, Outcome] = {}
    with inside_tests(tests_dir), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        loader = unittest.TestLoader()
        suite = unittest.TestSuite()
        for identifier in wanted:
            try:
                suite.addTests(loader.loadTestsFromName(identifier))
            except unittest.SkipTest as skip:  # the module skips itself at import (a missing package or database)
                loading[identifier] = {"outcome": "skipped", "detail": str(skip)[:300]}
            except Exception as error:  # an id that names nothing: recorded, the others still run
                loading[identifier] = {"outcome": "error", "detail": f"not loadable: {error.__class__.__name__}"}
        suite.run(recorder)
    outcomes: dict[str, Outcome] = {}
    for identifier in wanted:
        if identifier in recorder.outcomes:
            outcomes[identifier] = recorder.outcomes[identifier]
        elif identifier in loading:
            outcomes[identifier] = loading[identifier]
        else:
            fixture = next(
                (entry for name, entry in recorder.fixtures.items() if identifier.startswith(name + ".")), None
            )
            outcomes[identifier] = fixture if fixture is not None else {"outcome": NOT_RUN}
    return outcomes


def _junit_outcome(case: ElementTree.Element) -> Outcome:
    for tag, outcome in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
        child = case.find(tag)
        if child is not None:
            detail = child.get("message") or (child.text or "")
            return {"outcome": outcome, **({"detail": detail.strip()[:300]} if detail.strip() else {})}
    return {"outcome": PASSED}


def read_junit(paths: Iterable[Path], ids: Sequence[str]) -> dict[str, Outcome]:
    """The outcome of each id in the JUnit XML files; an id with no test case is not run, one seen twice keeps the
    worse outcome. Raises ValueError for a file that is not XML."""
    found: dict[str, list[Outcome]] = {}
    for path in paths:
        try:
            root = ElementTree.parse(path).getroot()
        except ElementTree.ParseError as error:
            raise ValueError(f"{path}: not JUnit XML ({error})") from error
        for case in root.iter("testcase"):
            name = f"{case.get('classname', '')}.{case.get('name', '')}"
            for identifier in ids:
                if name == identifier or name.endswith("." + identifier):
                    found.setdefault(identifier, []).append(_junit_outcome(case))
    outcomes: dict[str, Outcome] = {}
    for identifier in ids:
        seen = found.get(identifier, [])
        failing = [entry for entry in seen if entry["outcome"] != PASSED]
        outcomes[identifier] = failing[0] if failing else (seen[0] if seen else {"outcome": NOT_RUN})
    return outcomes


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_context() -> dict[str, Any]:
    """The commit, whether the assignment's working tree equals it, the interpreter and the evidence flags (names and
    values of the A4_REQUIRE variables only; never a URL or a secret)."""

    def git(*arguments: str) -> str | None:
        try:
            done = subprocess.run(
                ("git", "-C", str(ASSIGNMENT), *arguments), capture_output=True, text=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    changes = git("status", "--porcelain", "--", ".")
    return {
        "commit": git("rev-parse", "HEAD"),
        "tree_equals_commit": changes == "" if changes is not None else None,
        "python": platform.python_version(),
        "flags": {name: os.environ.get(name, "") for name in FLAGS},
        "database_url_set": bool(os.environ.get("A4_TEST_DATABASE_URL")),
    }


def write_new(path: Path, text: str) -> None:
    """Write ASCII text to a file that must not exist yet."""
    text.encode("ascii")
    with path.open("x", encoding="ascii") as handle:
        handle.write(text)


def counts(outcomes: Mapping[str, Outcome]) -> dict[str, int]:
    tally: dict[str, int] = {}
    for entry in outcomes.values():
        tally[entry["outcome"]] = tally.get(entry["outcome"], 0) + 1
    return dict(sorted(tally.items()))
