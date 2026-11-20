"""Tests for the development ledger in scripts/workflow.py.

Standard library only. Every test builds its own small directory tree, so the
tests do not depend on the state of the real planning directory. A test that
needs Git creates a throwaway repository and is skipped when Git is missing.
Credential-shaped samples come from tests/samples.py, which assembles them at
run time.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import errno
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import workflow  # noqa: E402
from samples import credential_samples, literal_credential_urls, template_urls  # noqa: E402

MILESTONES = {
    "schema": workflow.MILESTONE_SCHEMA,
    "milestones": [
        {"id": "M0", "title": "Planning", "depends_on": [], "exit": ["The plan is reviewed"]},
        {"id": "M1", "title": "Build", "depends_on": ["M0"], "exit": ["The tests pass"]},
    ],
}

ZERO_DIGEST = "0" * 64
ABSENT = object()
UNDER_BUILD = "evidence lies under build/, a directory that is never reviewed or shipped"


def decision_text(number: str, status: str = "proposed", *header: str) -> str:
    """A well-formed decision record with the given Status text and optional further header lines."""
    lines = [
        "- Captured at (UTC): 2026-11-19T07:00:00Z",
        f"- Status: {status}",
        "- Milestone: M0",
        "- Source: owner request",
        *header,
    ]
    return (
        f"# ADR {number}: Example\n\n" + "\n".join(lines) + "\n\n"
        "## Context\n\ntext\n\n## Decision\n\ntext\n\n## Alternatives\n\ntext\n\n"
        "## Consequences\n\n- Grading risk: low.\n- Technical risk: low.\n"
    )


def make_tree(base: Path) -> Path:
    """A minimal directory that passes every rule."""
    root = base / "work"
    (root / "planning" / "evidence").mkdir(parents=True)
    (root / "scripts").mkdir()
    (root / "AGENTS.md").write_text("# Rules\n", encoding="ascii")
    (root / "README.md").write_text("# Project\n", encoding="ascii")
    (root / "planning" / "README.md").write_text("# Planning\n", encoding="ascii")
    (root / "planning" / "milestones.json").write_text(json.dumps(MILESTONES), encoding="ascii")
    (root / "scripts" / "workflow.py").write_text("# stand-in\n", encoding="ascii")
    (root / "planning" / "STATUS.md").write_text(workflow.render_status(root), encoding="ascii")
    return root


def run_cli(root: Path, *arguments: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = workflow.main(["--root", str(root), *arguments])
    return code, out.getvalue(), err.getvalue()


def snapshot(root: Path) -> dict[str, str]:
    """Digest of every file below root, the .git directory included when there is one."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def event_files(root: Path) -> list[Path]:
    return sorted((root / "planning" / "events").glob("*.json"))


def load_event(path: Path) -> dict[str, Any]:
    event: dict[str, Any] = json.loads(path.read_text(encoding="ascii"))
    return event


def digest_entry(path: Path, root: Path) -> dict[str, object]:
    return {"path": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def forge_event(
    root: Path,
    kind: str = "note",
    at: dt.datetime | None = None,
    file_kind: str | None = None,
    prefix: str | None = None,
    **fields: object,
) -> Path:
    """Write a correctly sealed and named event whose content the tool itself would not write.

    A field given as ABSENT is left out. The stamp lies in the future unless at
    names the moment, so a forged event sorts after every event that the tool
    records during a test. file_kind and prefix replace the kind and the seal
    prefix that the file name and the id would otherwise carry.
    """
    moment = at or dt.datetime(2099, 1, 1, 0, 0, 0, len(event_files(root)), tzinfo=dt.UTC)
    event: dict[str, object] = {
        "schema": workflow.LEDGER_SCHEMA,
        "kind": kind,
        "recorded_at_utc": moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "summary": "Forged for a test",
        "git": {"branch": None, "revision": None, "dirty": None},
        "evidence": [],
        "previous": workflow.ledger_tips(root),
        **fields,
    }
    event = {name: value for name, value in event.items() if value is not ABSENT}
    stamp = moment.strftime(workflow.STAMP_FORMAT)
    seal_prefix = prefix or workflow.compute_seal({**event, "id": ""})[:10]
    event["id"] = f"{stamp}-{file_kind or kind}-{seal_prefix}"
    event["seal"] = workflow.compute_seal(event)
    target = root / "planning" / "events" / f"{event['id']}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(event, indent=2, sort_keys=True) + "\n", encoding="ascii")
    return target


def stamp_moment(event: Path) -> dt.datetime:
    """The moment in the name of an event file."""
    stamp = event.name[: workflow.STAMP_LENGTH]
    return dt.datetime.strptime(stamp, workflow.STAMP_FORMAT).replace(tzinfo=dt.UTC)


@contextlib.contextmanager
def listed_in_lower_case(directory: str) -> Iterator[None]:
    """Make every directory with this name list its entries in lower case.

    A file system that ignores letter case opens a file under any spelling but
    lists it as it was stored. Listing in lower case a file whose real name is
    not lower case shows that view on every file system.
    """
    real = Path.iterdir

    def listing(self: Path) -> Iterator[Path]:
        for child in real(self):
            yield child.with_name(child.name.lower()) if self.name == directory else child

    with mock.patch.object(Path, "iterdir", listing):
        yield


@contextlib.contextmanager
def entries_that_cannot_be_examined(directory: Path, error: int = errno.EACCES) -> Iterator[None]:
    """Make every entry of the directory fail to be examined with this error, as without search permission.

    The pathlib predicates answer False for such an error instead of raising, as
    they do from Python 3.14 on, so a test under this context holds on every
    interpreter and for every user, also one who can search any directory.
    """
    real_lstat, real_stat = os.lstat, os.stat

    def failing(real: Any) -> Any:
        def examine(path: Any, *arguments: Any, **options: Any) -> os.stat_result:
            named = isinstance(path, str | bytes | os.PathLike) and options.get("dir_fd") is None
            if named and Path(os.fsdecode(path)).parent == directory:
                raise OSError(error, os.strerror(error), os.fsdecode(path))
            result: os.stat_result = real(path, *arguments, **options)
            return result

        return examine

    def quiet(predicate: Any) -> Any:
        def answer(self: Path, *arguments: Any, **options: Any) -> bool:
            try:
                return bool(predicate(self, *arguments, **options))
            except OSError:
                return False

        return answer

    predicates = {name: quiet(getattr(Path, name)) for name in ("exists", "is_dir", "is_file", "is_symlink")}
    with (
        mock.patch.object(os, "lstat", failing(real_lstat)),
        mock.patch.object(os, "stat", failing(real_stat)),
        mock.patch.multiple(Path, **predicates),
    ):
        yield


class TreeCase(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.base = Path(self._directory.name).resolve()
        self.isolate_git()
        self.root = make_tree(self.base)

    def isolate_git(self) -> None:
        """Keep this machine out of every test: its Git settings, a hook that runs the tests,
        and a repository that happens to enclose the temporary directory."""
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for name in [name for name in os.environ if name.startswith("GIT_")]:
            del os.environ[name]
        os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
        os.environ["GIT_CONFIG_SYSTEM"] = os.devnull
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        os.environ["GIT_CEILING_DIRECTORIES"] = str(self.base.parent)
        os.environ["XDG_CONFIG_HOME"] = str(self.base / "no-configuration")

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def link(self, relative: str, target: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.symlink_to(target)
        except OSError:
            self.skipTest("this file system does not support symbolic links")
        return path

    def three_links(self) -> list[str]:
        """A link to a file, a link to a directory and a dangling link."""
        self.write("docs/real.md", "text\n")
        self.link("docs/alias.md", "real.md")
        self.link("vendor", "docs")
        self.link("dangling.md", "nowhere.md")
        return ["docs/alias.md", "vendor", "dangling.md"]

    def lock(self, path: Path) -> None:
        """Take every permission from a file; skip the test where that does not stop this user."""
        path.chmod(0)
        self.addCleanup(path.chmod, 0o644)
        try:
            path.read_bytes()
        except OSError:
            return
        self.skipTest("this user can read a file that has no permissions")

    def record(self, summary: str, *evidence: str, kind: str = "note") -> Path:
        """Record an event, a note unless kind says otherwise, through the command line; return the new event file."""
        before = set(event_files(self.root))
        arguments = [item for path in evidence for item in ("--evidence", path)]
        code, _out, err = run_cli(self.root, "record", "--kind", kind, "--summary", summary, *arguments)
        self.assertEqual(code, 0, err)
        (created,) = set(event_files(self.root)) - before
        return created

    def check_output(self) -> tuple[int, str]:
        code, out, _err = run_cli(self.root, "check")
        return code, out


class GitCase(TreeCase):
    """A tree inside a throwaway Git repository; by default the tree is the repository."""

    def repository_directory(self) -> Path:
        return self.root

    def setUp(self) -> None:
        super().setUp()
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        self.repository = self.repository_directory()
        self.git("init", "--quiet")

    def git(self, *arguments: str, data: bytes | None = None) -> str:
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        completed = subprocess.run(
            ["git", "-C", str(self.repository), *identity, *arguments], input=data, check=True, capture_output=True
        )
        return completed.stdout.decode("utf-8")

    def commit_all(self) -> None:
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "snapshot")

    def staged_output(self) -> tuple[int, str]:
        code, out, _err = run_cli(self.root, "check", "--staged")
        return code, out


class LedgerTests(TreeCase):
    def test_minimal_tree_passes_every_rule(self) -> None:
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        self.assertIn(f"{len(workflow.RULES)} of {len(workflow.RULES)} rules passed", out)

    def test_record_writes_a_sealed_event_with_the_evidence_digest(self) -> None:
        evidence = self.write("planning/evidence/report.json", '{"ok": true}\n')
        code, out, err = run_cli(
            self.root, "record", "--kind", "change", "--summary", "Added the report", "--evidence", str(evidence)
        )
        self.assertEqual(code, 0, err)
        (path,) = event_files(self.root)
        self.assertIn(path.name, out)
        event = load_event(path)
        self.assertEqual(event["schema"], workflow.LEDGER_SCHEMA)
        self.assertEqual(event["kind"], "change")
        self.assertEqual(f"{event['id']}.json", path.name)
        self.assertEqual(event["seal"], workflow.compute_seal(event))
        self.assertEqual(event["evidence"], [digest_entry(evidence, self.root)])
        self.assertEqual(event["previous"], [])
        self.assertEqual(set(event["git"]), {"branch", "revision", "dirty"})
        self.assertEqual(self.check_output()[0], 0)

    def test_an_edited_event_is_detected(self) -> None:
        path = self.record("Original wording")
        path.write_text(path.read_text(encoding="ascii").replace("Original", "Changed"), encoding="ascii")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  ledger", out)
        self.assertIn("the event was edited", out)

    def test_a_renamed_event_is_detected(self) -> None:
        path = self.record("Stays in place")
        path.rename(path.with_name("20200101T000000000000Z-note-0123456789.json"))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("the id does not match the file name", out)

    def test_every_event_names_the_tips_it_was_written_after(self) -> None:
        first, second, third = self.record("First"), self.record("Second"), self.record("Third")
        self.assertEqual(load_event(first)["previous"], [])
        self.assertEqual(load_event(second)["previous"], [first.stem])
        self.assertEqual(load_event(third)["previous"], [second.stem])
        self.assertEqual(self.check_output()[0], 0)

    def test_previous_is_part_of_the_sealed_body(self) -> None:
        self.record("First")
        second = self.record("Second")
        event = load_event(second)
        event["previous"] = []
        second.write_text(json.dumps(event, indent=2, sort_keys=True) + "\n", encoding="ascii")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{second.name}: the seal does not match the content; the event was edited", out)

    def test_a_deleted_event_leaves_a_missing_predecessor(self) -> None:
        first, second, third = self.record("First"), self.record("Second"), self.record("Third")
        for label, deleted, successor in (("middle", second, third), ("first", first, second)):
            with self.subTest(label):
                content = deleted.read_bytes()
                deleted.unlink()
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn("FAIL  ledger", out)
                expected = f"the predecessor {deleted.stem} is missing; an event was deleted or renamed"
                self.assertIn(f"planning/events/{successor.name}: {expected}", out)
                deleted.write_bytes(content)
        self.assertEqual(self.check_output()[0], 0)

    def test_outside_git_a_deleted_tip_leaves_a_consistent_chain(self) -> None:
        # No event names the newest one, so outside Git its deletion leaves a consistent chain.
        # GitLedgerTests covers the same deletion inside a repository, where it is reported.
        self.record("First")
        self.record("Second").unlink()
        self.assertEqual(self.check_output()[0], 0)

    def test_branches_that_grew_apart_and_merged_are_accepted(self) -> None:
        base = self.record("Common ancestor")
        left = self.record("Written on one branch")
        aside = self.base / left.name
        left.rename(aside)
        right = self.record("Written on the other branch")
        aside.rename(left)
        self.assertEqual(load_event(left)["previous"], [base.stem])
        self.assertEqual(load_event(right)["previous"], [base.stem])
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        merged = self.record("Written after the merge")
        self.assertEqual(load_event(merged)["previous"], sorted([left.stem, right.stem]))
        self.assertEqual(self.check_output()[0], 0)

    def test_an_event_needs_a_sorted_list_of_event_ids_as_previous(self) -> None:
        first, second = self.record("First"), self.record("Second")
        shapes: dict[str, object] = {
            "missing": ABSENT,
            "not a list": first.stem,
            "not an event id": ["latest"],
            "not sorted": [second.stem, first.stem],
            "repeated": [second.stem, second.stem],
        }
        for label, previous in shapes.items():
            with self.subTest(label):
                forged = forge_event(self.root, previous=previous)
                code, out = self.check_output()
                self.assertEqual(code, 1)
                problem = "previous is not a sorted list of event ids"
                self.assertIn(f"planning/events/{forged.name}: {problem}", out)
                forged.unlink()
        forge_event(self.root, previous=[first.stem, second.stem])
        self.assertEqual(self.check_output()[0], 0)

    def test_an_event_moved_into_a_subdirectory_is_reported(self) -> None:
        path = self.record("Only event")
        (path.parent / "old").mkdir()
        path.rename(path.parent / "old" / path.name)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/events/old: unexpected directory in the ledger", out)

    def test_changed_evidence_is_detected(self) -> None:
        evidence = self.write("planning/evidence/report.json", '{"ok": true}\n')
        self.record("Added the report", str(evidence))
        evidence.write_text('{"ok": false}\n', encoding="ascii")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  evidence", out)
        self.assertIn("referenced file changed after it was recorded: planning/evidence/report.json", out)

    def test_deleted_evidence_is_detected(self) -> None:
        evidence = self.write("planning/evidence/report.json", "{}\n")
        self.record("Added the report", str(evidence))
        evidence.unlink()
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("referenced file is missing: planning/evidence/report.json", out)

    def test_refused_summaries_write_nothing(self) -> None:
        sample = credential_samples()["nvidia api key"]
        refused = {
            "the summary is empty": "   ",
            "the summary is not ASCII": "caf" + chr(0xE9),
            f"the summary is longer than {workflow.SUMMARY_LIMIT} characters": "x" * (workflow.SUMMARY_LIMIT + 1),
            "the summary looks like a credential (nvidia api key)": f"the value is {sample}",
        }
        for expected, summary in refused.items():
            with self.subTest(expected):
                code, _out, err = run_cli(self.root, "record", "--kind", "note", "--summary", summary)
                self.assertEqual(code, 2)
                self.assertIn(f"error: {expected}", err)
        self.assertEqual(event_files(self.root), [])

    def test_a_refused_credential_summary_is_not_echoed(self) -> None:
        sample = credential_samples()["github token"]
        _code, out, err = run_cli(self.root, "record", "--kind", "note", "--summary", f"value {sample}")
        self.assertNotIn(sample, out + err)

    def test_refused_evidence_is_named_and_nothing_more_is_recorded(self) -> None:
        outside = self.base / "outside.txt"
        outside.write_text("x\n", encoding="ascii")
        existing = self.record("First event")
        self.write("planning/evidence/dist/report.json", "{}\n")
        self.write("planning/evidence/credentials.json", "{}\n")
        self.write("docs/notes.json", "{}\n")
        roots = "evidence must lie under planning/evidence, planning/decisions or planning/prompts"
        refused = [
            ("evidence file does not exist", "planning/evidence/none.json"),
            ("evidence is outside the assignment directory", str(outside)),
            ("an event cannot be evidence for another event", str(existing)),
            (
                "evidence lies under dist/, a directory that is never reviewed or shipped",
                "planning/evidence/dist/report.json",
            ),
            ("evidence has a forbidden file name (oauth or sign-in state)", "planning/evidence/credentials.json"),
            (roots, "docs/notes.json"),
            (roots, "README.md"),
            (roots, "planning/STATUS.md"),
            (roots, "planning/milestones.json"),
        ]
        for expected, path in refused:
            with self.subTest(expected):
                code, _out, err = run_cli(
                    self.root, "record", "--kind", "note", "--summary", "Second event", "--evidence", path
                )
                self.assertEqual(code, 2)
                self.assertIn(f"error: {expected}: {path}", err)
        self.assertEqual(event_files(self.root), [existing])

    def test_an_identical_event_in_one_instant_is_refused_and_never_overwritten(self) -> None:
        moment = dt.datetime(2026, 11, 19, 7, 0, 0, 123456, tzinfo=dt.UTC)
        # Two writers that read the ledger at the same time see the same tips.
        with mock.patch.object(workflow, "ledger_tips", return_value=[]):
            first = workflow.append_event(self.root, "note", "Same content", now=moment)
            self.assertEqual(first.name[:21], "20261119T070000123456")
            content = first.read_bytes()
            with self.assertRaisesRegex(workflow.LedgerError, "an identical event already exists"):
                workflow.append_event(self.root, "note", "Same content", now=moment)
        self.assertEqual(first.read_bytes(), content)
        self.assertEqual(sorted((self.root / "planning" / "events").iterdir()), [first])
        # A writer that comes afterwards names the first event, so its event is a different one. It
        # must also be stamped later than the event it names, so in the same instant it is refused.
        with self.assertRaisesRegex(workflow.LedgerError, "which is not later than the ledger tip"):
            workflow.append_event(self.root, "note", "Same content", now=moment)
        second = workflow.append_event(self.root, "note", "Same content", now=moment + dt.timedelta(microseconds=1))
        self.assertEqual(load_event(second)["previous"], [first.stem])
        self.assertEqual(self.check_output()[0], 0)

    def test_run_records_the_exit_status_and_never_the_arguments(self) -> None:
        marker = "ARGUMENT-THAT-MUST-NOT-BE-STORED"
        code, _out, _err = run_cli(
            self.root, "run", "--label", "exit probe", "--", sys.executable, "-c", "import sys; sys.exit(3)", marker
        )
        self.assertEqual(code, 3)
        (path,) = event_files(self.root)
        text = path.read_text(encoding="ascii")
        self.assertNotIn(marker, text)
        self.assertNotIn("sys.exit", text)
        event = json.loads(text)
        self.assertEqual(event["run"]["label"], "exit probe")
        self.assertEqual(event["run"]["exit_code"], 3)
        self.assertGreaterEqual(event["run"]["duration_seconds"], 0)
        self.assertEqual(self.check_output()[0], 0)

    def test_run_reports_a_command_that_cannot_start(self) -> None:
        code, _out, err = run_cli(self.root, "run", "--label", "missing tool", "--", "no-such-command-a4-ledger")
        self.assertEqual(code, 127)
        self.assertIn("could not be started", err)
        self.assertEqual(json.loads(event_files(self.root)[0].read_text(encoding="ascii"))["run"]["exit_code"], 127)

    def test_run_needs_a_command(self) -> None:
        code, _out, err = run_cli(self.root, "run", "--label", "nothing", "--")
        self.assertEqual(code, 2)
        self.assertIn("no command given", err)

    def test_run_refuses_a_label_that_cannot_be_recorded_before_it_runs_the_command(self) -> None:
        marker = self.root / "the-command-ran.txt"
        script = f"import pathlib; pathlib.Path({str(marker)!r}).write_text('x')"
        label = "x" * (workflow.SUMMARY_LIMIT - 10)
        code, _out, err = run_cli(self.root, "run", "--label", label, "--", sys.executable, "-c", script)
        self.assertEqual(code, 2)
        self.assertIn("error: the label does not fit the recorded summary", err)
        self.assertFalse(marker.exists(), "the command ran although its result could not be recorded")
        self.assertEqual(event_files(self.root), [])

    def test_run_refuses_a_clock_behind_the_ledger_tip_before_it_runs_the_command(self) -> None:
        first = self.record("First")
        marker = self.root / "the-command-ran.txt"
        script = f"import pathlib; pathlib.Path({str(marker)!r}).write_text('x')"
        with mock.patch.object(workflow, "utc_now", return_value=stamp_moment(first)):
            code, _out, err = run_cli(self.root, "run", "--label", "probe", "--", sys.executable, "-c", script)
        self.assertEqual(code, 2)
        self.assertIn(f"which is not later than the ledger tip {first.stem}", err)
        self.assertFalse(marker.exists(), "the command ran although its result could not be recorded")
        self.assertEqual(event_files(self.root), [first])


class LedgerGuardTests(TreeCase):
    """Each check of an event file, the order of the chain and the safety of a write.

    The forged events are what a writer other than the tool could leave; each
    breaks one rule, which the check must name.
    """

    def assert_forged_finding(self, forged: Path, problem: str) -> None:
        code, out = self.check_output()
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL  ledger\n", out)
        self.assertIn(f"planning/events/{forged.name}: {problem}\n", out)

    def test_each_identity_guard_names_the_part_of_a_forged_event_that_disagrees(self) -> None:
        self.record("First")
        cases: dict[str, dict[str, Any]] = {
            "unknown schema": {"schema": "a4-ledger/0"},
            "the kind does not match the file name or is unknown": {"file_kind": "change"},
            "recorded_at_utc is not a UTC timestamp": {"recorded_at_utc": "yesterday"},
            "recorded_at_utc does not match the file name": {"recorded_at_utc": "2099-01-01T00:00:01.000000Z"},
            "the seal prefix in the file name does not match the content": {"prefix": "0123456789"},
        }
        for problem, arguments in cases.items():
            with self.subTest(problem):
                forged = forge_event(self.root, **arguments)
                self.assert_forged_finding(forged, problem)
                forged.unlink()
        unknown = forge_event(self.root, "bogus")
        self.assert_forged_finding(unknown, "the kind does not match the file name or is unknown")
        unknown.unlink()
        self.assertEqual(self.check_output()[0], 0)

    def test_an_evidence_entry_that_leaves_the_assignment_is_reported_and_never_read(self) -> None:
        outside = self.base / "outside.txt"
        outside.write_text("x\n", encoding="ascii")
        self.record("First")
        for path in (str(outside), "../outside.txt", "planning/evidence/../../outside.txt"):
            with self.subTest(path):
                forged = forge_event(self.root, evidence=[{"path": path, "sha256": ZERO_DIGEST}])
                self.assert_forged_finding(forged, "an evidence entry is not a relative path with a SHA-256 digest")
                # Hashed, the file would differ from the zero digest; the evidence rule never reads it.
                self.assertIn("PASS  evidence\n", self.check_output()[1])
                forged.unlink()

    def test_a_digest_with_a_final_line_feed_is_not_a_digest(self) -> None:
        evidence = self.write("planning/evidence/report.json", "{}\n")
        entry = digest_entry(evidence, self.root)
        forged = forge_event(self.root, evidence=[{**entry, "sha256": f"{entry['sha256']}\n"}])
        self.assert_forged_finding(forged, "an evidence entry is not a relative path with a SHA-256 digest")
        self.assertNotIn("changed after it was recorded", self.check_output()[1])

    def test_a_run_event_needs_a_label_an_exit_code_and_a_duration(self) -> None:
        self.record("First")
        shapes: dict[str, object] = {"no details": ABSENT, "no exit code": {"label": "x", "duration_seconds": 1}}
        for label, details in shapes.items():
            with self.subTest(label):
                forged = forge_event(self.root, "run", run=details)
                self.assert_forged_finding(forged, "a run event needs a label, an exit code and a duration")
                forged.unlink()

    def test_a_file_in_the_ledger_that_is_not_an_event_is_reported(self) -> None:
        self.record("First")
        self.write("planning/events/notes.txt", "x\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/events/notes.txt: unexpected file in the ledger\n", out)

    def test_an_event_whose_summary_looks_like_a_credential_is_reported_by_name_only(self) -> None:
        sample = credential_samples()["slack token"]
        forged = forge_event(self.root, summary=f"value {sample}")
        self.assert_forged_finding(forged, "the summary looks like a credential")
        self.assertNotIn(sample, self.check_output()[1])

    def test_a_clock_that_reads_no_later_than_the_ledger_tip_is_refused(self) -> None:
        first = self.record("First")
        tip = stamp_moment(first)
        for label, moment in {"behind": tip - dt.timedelta(minutes=5), "the same instant": tip}.items():
            with self.subTest(label), mock.patch.object(workflow, "utc_now", return_value=moment):
                code, _out, err = run_cli(self.root, "record", "--kind", "note", "--summary", "Second")
                self.assertEqual(code, 2)
                reading = moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                self.assertIn(
                    f"error: the clock reads {reading}, which is not later than the ledger tip {first.stem};", err
                )
        self.assertEqual(event_files(self.root), [first])
        self.assertEqual(self.check_output()[0], 0)

    def test_a_tip_stamped_ahead_of_the_clock_is_named_and_not_blamed_on_this_clock(self) -> None:
        # A machine whose clock ran eight hours ahead wrote the tip; this clock is right.
        with mock.patch.object(workflow, "utc_now", return_value=workflow.utc_now() + dt.timedelta(hours=8)):
            tip = self.record("Written by a clock that ran ahead")
        reading = stamp_moment(tip).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        explained = (
            f"which is not later than the ledger tip {tip.stem}; the tip, stamped {reading}, is ahead of this clock "
            "or level with it, which does not by itself mean that this clock is wrong, as the clock that wrote the "
            "tip may have run ahead: an event must be stamped after the events it follows, so correct this clock if "
            f"it runs behind, otherwise wait until it passes {reading}, and record again"
        )
        commands = {
            "record": ("record", "--kind", "note", "--summary", "Second"),
            "run": ("run", "--label", "probe", "--", sys.executable, "-c", "pass"),
            "check --record": ("check", "--record"),
        }
        for label, command in commands.items():
            with self.subTest(label):
                code, _out, err = run_cli(self.root, *command)
                self.assertEqual(code, 2)
                self.assertIn(explained, err)
        self.assertEqual(event_files(self.root), [tip])
        self.assertEqual(list((self.root / "planning" / "evidence").iterdir()), [])

    def test_the_check_warns_about_every_event_stamped_later_than_its_clock(self) -> None:
        past = self.record("Written in the past")
        ahead = [forge_event(self.root), forge_event(self.root)]
        self.assertEqual(load_event(ahead[1])["previous"], [ahead[0].stem])
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        self.assertIn(f"{len(workflow.RULES)} of {len(workflow.RULES)} rules passed", out)
        self.assertEqual(out.count("\nWARN  "), 2)
        for event in ahead:
            reading = stamp_moment(event).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            self.assertIn(f"WARN  planning/events/{event.name}: stamped {reading}, later than the clock of this", out)
        self.assertIn("no event can be recorded until the clock passes that time: if the clock that wrote it", out)
        self.assertNotIn(past.name, out)
        for event in ahead:
            event.unlink()
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        self.assertNotIn("WARN", out)

    def test_an_event_stamped_no_later_than_a_predecessor_is_reported(self) -> None:
        first = self.record("First")
        tip = stamp_moment(first)
        for label, moment in {"earlier": tip - dt.timedelta(seconds=1), "the same instant": tip}.items():
            with self.subTest(label):
                forged = forge_event(self.root, at=moment)
                self.assertEqual(load_event(forged)["previous"], [first.stem])
                problem = f"the event is not stamped later than its predecessor {first.stem}"
                self.assert_forged_finding(forged, f"{problem}; a clock ran behind when it was written")
                forged.unlink()

    def test_extra_fields_cannot_replace_the_fields_every_event_carries(self) -> None:
        for field in ("evidence", "previous", "summary", "git", "id", "seal"):
            with self.subTest(field), self.assertRaises(ValueError):
                workflow.append_event(self.root, "note", "Valid summary", extra={field: []})
        self.assertEqual(event_files(self.root), [])

    def test_a_write_that_fails_leaves_neither_an_event_nor_a_temporary_file(self) -> None:
        first = self.record("First")
        events = self.root / "planning" / "events"
        with mock.patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            code, _out, err = run_cli(self.root, "record", "--kind", "note", "--summary", "Second")
        self.assertEqual(code, 2)
        expected = (
            "the event could not be written (No space left on device); the ledger is unchanged, so record it again"
        )
        self.assertEqual(err, f"error: {expected}\n")
        self.assertEqual(sorted(events.iterdir()), [first])
        with mock.patch.object(os, "fsync", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            run_cli(self.root, "record", "--kind", "note", "--summary", "Second")
        self.assertEqual(sorted(events.iterdir()), [first])
        second = self.record("Second")
        self.assertEqual(load_event(second)["previous"], [first.stem])
        self.assertEqual(self.check_output()[0], 0)

    def test_a_file_system_without_hard_links_still_gets_whole_events_and_no_overwrite(self) -> None:
        refusal = OSError(errno.EPERM, "Operation not permitted")
        with mock.patch.object(os, "link", side_effect=refusal):
            first = self.record("First")
        self.assertEqual(load_event(first)["summary"], "First")
        moment = dt.datetime(2099, 1, 1, tzinfo=dt.UTC)
        with (
            mock.patch.object(os, "link", side_effect=refusal),
            mock.patch.object(workflow, "ledger_tips", return_value=[]),
        ):
            second = workflow.append_event(self.root, "note", "Same content", now=moment)
            content = second.read_bytes()
            with self.assertRaisesRegex(workflow.LedgerError, "an identical event already exists"):
                workflow.append_event(self.root, "note", "Same content", now=moment)
        self.assertEqual(second.read_bytes(), content)
        self.assertEqual(sorted((self.root / "planning" / "events").iterdir()), [first, second])

    def test_an_event_file_that_holds_no_event_is_never_a_tip_and_is_named_with_its_remedy(self) -> None:
        first = self.record("First")
        empty = self.write("planning/events/20261119T070000000000Z-note-0123456789.json", "")
        self.assertEqual(workflow.ledger_tips(self.root), [first.stem])
        second = self.record("Second")
        self.assertEqual(load_event(second)["previous"], [first.stem])
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{empty.name}: the file is empty; {workflow.UNREADABLE_EVENT}\n", out)
        empty.unlink()
        self.assertEqual(self.check_output()[0], 0)

    def test_an_unreadable_event_file_that_an_event_names_asks_for_its_content_back(self) -> None:
        self.record("First")
        broken = self.write("planning/events/20261119T070000000000Z-note-0123456789.json", '{"schema": ')
        tips = workflow.ledger_tips(self.root)
        named = forge_event(self.root, previous=sorted([broken.stem, *tips]))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        remedy = f"and {named.stem} names it as a predecessor: restore it from the last commit or a backup"
        self.assertIn(f"planning/events/{broken.name}: the file is not a JSON object in ASCII, {remedy}\n", out)
        self.lock(broken)
        self.assertIn(
            f"planning/events/{broken.name}: the file cannot be read (Permission denied), {remedy}\n",
            self.check_output()[1],
        )

    def test_a_temporary_file_of_an_interrupted_write_is_named_with_its_remedy(self) -> None:
        first = self.record("First")
        leftover = self.write(f"planning/events/.{first.name}.0a1b2c3d4e5f{workflow.PARTIAL_SUFFIX}", '{"sch')
        self.assertEqual(workflow.ledger_tips(self.root), [first.stem])
        code, out = self.check_output()
        self.assertEqual(code, 1)
        remedy = "a temporary file that an interrupted write left behind; it holds no event: delete it"
        self.assertIn(f"planning/events/{leftover.name}: {remedy}\n", out)
        self.assertNotIn("does not follow", out)

    def test_a_temporary_file_left_in_a_searched_directory_is_named_with_its_remedy(self) -> None:
        # The status page and the check reports are written the way events are. Such a file is named in every
        # directory that the check searches; the skipped directories, which never hold reviewed content, are not.
        leftovers = [
            "planning/.STATUS.md.0a1b2c3d4e5f.partial",
            "planning/evidence/.check-20261119T070000000000Z.json.0a1b2c3d4e5f.partial",
            "docs/notes.md.partial",
        ]
        skipped = ["build/.report.json.0a1b2c3d4e5f.partial", "node_modules/pkg/notes.md.partial"]
        self.assertTrue({"build", "node_modules"} <= workflow.SKIP_DIRECTORIES)
        for relative in [*leftovers, *skipped]:
            self.write(relative, "# Milestone status\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        remedy = "a temporary file that an interrupted write left behind: delete it"
        self.assertEqual(workflow.LEFTOVER_FILE, remedy)
        self.assertIn(
            "FAIL  ledger\n" + "".join(f"      {relative}: {remedy}\n" for relative in sorted(leftovers)), out
        )
        for relative in skipped:
            self.assertNotIn(relative, out)
        for relative in leftovers:
            (self.root / relative).unlink()
        self.assertEqual(self.check_output()[0], 0)

    def test_an_event_or_a_check_report_that_strict_json_refuses_is_never_written(self) -> None:
        refusal = "would not be valid JSON (a string or a key holds an unpaired surrogate), so it was not written"
        with self.assertRaisesRegex(workflow.LedgerError, rf"^the event {re.escape(refusal)}$"):
            workflow.append_event(self.root, "note", "Carries a lone surrogate", extra={"detail": "x" + chr(0xDCFF)})
        self.assertEqual(event_files(self.root), [])
        # A Git state that holds an unpaired surrogate, as storable() keeps git_state() from giving.
        state = {"branch": "work" + chr(0xDCFF), "revision": None, "dirty": None}
        with mock.patch.object(workflow, "git_state", return_value=state):
            code, _out, err = run_cli(self.root, "check", "--record")
        self.assertEqual((code, err), (2, f"error: the check report {refusal}\n"))
        self.assertEqual(list((self.root / "planning" / "evidence").iterdir()), [])
        self.assertEqual(event_files(self.root), [])
        self.assertEqual(list(self.root.rglob(f"*{workflow.PARTIAL_SUFFIX}")), [])


class MilestoneTests(TreeCase):
    def test_status_follows_the_latest_milestone_event(self) -> None:
        run_cli(self.root, "milestone", "--id", "M0", "--status", "in_progress", "--summary", "Planning started")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/STATUS.md: stale", out)
        code, out, _err = run_cli(self.root, "status")
        self.assertEqual(code, 0)
        self.assertIn("| M0 | Planning | in_progress |", out)
        self.assertIn("| M1 | Build | pending | none |", out)
        self.assertEqual(self.check_output()[0], 0)

    def test_a_missing_status_file_fails_the_check(self) -> None:
        (self.root / "planning" / "STATUS.md").unlink()
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/STATUS.md: missing", out)

    PLAN = (
        "| ID | Check | Milestone | Requirements |\n| --- | --- | --- | --- |\n"
        "| T-OBJ-01 | first | M0 | OBJ-01 |\n"
        "| T-OBJ-02 | second | M0, M1 | OBJ-01 |\n"
        "| T-OBJ-03 | third | M1 | OBJ-01 |\n"
    )
    REPORT = "planning/evidence/acceptance.json"
    RUN = "planning/evidence/run.json"
    REGISTER = "| ID | Requirement | Kind | Applies |\n| --- | --- | --- | --- |\n| OBJ-01 | First | must | always |\n"

    def setUp(self) -> None:
        super().setUp()
        self.write("planning/REQUIREMENTS.md", self.REGISTER)

    def test_a_waiver_needs_an_accepted_decision(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        self.write("planning/README.md", "# Planning\n\n[0001](decisions/0001-example.md)\n")
        waived: dict[str, object] = {"id": "T-OBJ-02", "status": "waived", "decision": "ADR 0001"}
        for status in ("proposed", "open", "rejected"):
            with self.subTest(status):
                self.write("planning/decisions/0001-example.md", decision_text("0001", status))
                code, _out, err = self.complete("M0", self.acceptance("M0", [*self.passed("T-OBJ-01"), waived]))
                self.assertEqual(code, 2)
                self.assertIn("check T-OBJ-02 is waived without an accepted decision record", err)
        self.assertEqual(event_files(self.root), [])

    def test_complete_is_refused_while_the_plan_has_gaps(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        self.write("planning/REQUIREMENTS.md", self.REGISTER + "| OBJ-02 | Second | must | always |\n")
        code, _out, err = self.complete("M0", self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02")))
        self.assertEqual(code, 2)
        self.assertIn("M0 cannot be completed while the trace command reports 1 gap(s) in the plan", err)
        self.assertEqual(event_files(self.root), [])

    def test_a_reopened_dependency_fails_the_check_for_its_dependant(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        self.assertEqual(self.complete("M0", self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02")))[0], 0)
        second = self.acceptance("M1", self.passed("T-OBJ-02", "T-OBJ-03"), name="acceptance-m1.json")
        self.assertEqual(self.complete("M1", second)[0], 0)
        run_cli(self.root, "status")
        self.assertEqual(self.check_output()[0], 0)
        run_cli(self.root, "milestone", "--id", "M0", "--status", "in_progress", "--summary", "Reopened")
        run_cli(self.root, "status")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("M1 is marked complete but its dependency M0 is not complete", out)

    def acceptance(self, milestone: str, checks: list[dict[str, object]], name: str = "acceptance.json") -> str:
        report = {"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": milestone, "checks": checks}
        return str(self.write(f"planning/evidence/{name}", json.dumps(report) + "\n"))

    def complete(self, milestone: str, *evidence: str) -> tuple[int, str, str]:
        arguments = [item for path in evidence for item in ("--evidence", path)]
        return run_cli(
            self.root, "milestone", "--id", milestone, "--status", "complete", "--summary", "Done", *arguments
        )

    def passed(self, *identifiers: str) -> list[dict[str, object]]:
        """Check entries that pass on the evidence of one run report, cited by path and digest."""
        entry = digest_entry(self.write(self.RUN, "{}\n"), self.root)
        return [{"id": item, "status": "pass", "evidence": [entry]} for item in identifiers]

    def test_complete_needs_exactly_one_acceptance_report(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        plain = str(self.write("planning/evidence/notes.json", "{}\n"))
        first = self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02"))
        second = self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02"), name="again.json")
        for label, evidence in {"none": (), "not a report": (plain,), "two reports": (first, second)}.items():
            with self.subTest(label):
                code, _out, err = self.complete("M0", *evidence)
                self.assertEqual(code, 2)
                self.assertIn("exactly one acceptance report", err)
        self.assertEqual(event_files(self.root), [])

    def test_complete_is_recorded_when_every_exit_check_is_settled(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        self.write("planning/decisions/0001-example.md", decision_text("0001", "accepted"))
        self.write("planning/README.md", "# Planning\n\n[0001](decisions/0001-example.md)\n")
        waived: dict[str, object] = {"id": "T-OBJ-02", "status": "waived", "decision": "ADR 0001"}
        checks = [*self.passed("T-OBJ-01"), waived]
        code, out, err = self.complete("M0", self.acceptance("M0", checks))
        self.assertEqual(code, 0, err)
        self.assertIn("M0: 2 exit checks settled; 1 waived by decision", out)
        self.assertEqual(workflow.milestone_status(self.root)["M0"][0], "complete")
        run_cli(self.root, "status")
        code, out = self.check_output()
        self.assertEqual(code, 0, out)

    def test_each_gap_in_an_acceptance_report_is_named_and_nothing_is_recorded(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        both = self.passed("T-OBJ-01", "T-OBJ-02")

        def second(**fields: object) -> list[dict[str, object]]:
            return [both[0], {"id": "T-OBJ-02", **fields}]

        def citing(path: str, digest: str = ZERO_DIGEST) -> list[dict[str, object]]:
            return second(status="pass", evidence=[{"path": path, "sha256": digest}])

        readme = hashlib.sha256((self.root / "README.md").read_bytes()).hexdigest()
        outside = "cites evidence that is not a file under planning/evidence/ other than the report"
        cases: dict[str, tuple[str, list[dict[str, object]]]] = {
            "exit check T-OBJ-02 is missing from the acceptance report": ("M0", both[:1]),
            "check T-OBJ-03 is not an exit check of M0": ("M0", [*both, *self.passed("T-OBJ-03")]),
            "check T-OBJ-01 is listed more than once": ("M0", [*both, both[0]]),
            "check T-OBJ-02 passes without evidence": ("M0", second(status="pass", evidence=[])),
            "check T-OBJ-02 has an evidence entry that is not an object with path and sha256": (
                "M0",
                second(status="pass", evidence=[self.RUN]),
            ),
            "check T-OBJ-02 cites evidence that is missing: planning/evidence/none.json": (
                "M0",
                citing("planning/evidence/none.json"),
            ),
            f"check T-OBJ-02 cites evidence that changed after it was recorded: {self.RUN}": ("M0", citing(self.RUN)),
            f"check T-OBJ-02 {outside}: README.md": ("M0", citing("README.md", readme)),
            f"check T-OBJ-02 {outside}: {self.REPORT}": ("M0", citing(self.REPORT)),
            "check T-OBJ-02 is waived without an accepted decision record": (
                "M0",
                second(status="waived", decision="ADR 0042"),
            ),
            "check T-OBJ-02 has status 'deferred'; use pass or waived": ("M0", second(status="deferred")),
            "the acceptance report is for 'M1', not for M0": ("M1", both),
        }
        for expected, (milestone, checks) in cases.items():
            with self.subTest(expected):
                code, _out, err = self.complete("M0", self.acceptance(milestone, checks))
                self.assertEqual(code, 2)
                self.assertIn(expected, err)
        self.assertEqual(event_files(self.root), [])

    def test_a_document_that_is_not_an_acceptance_report_is_a_problem_not_an_error(self) -> None:
        documents = {
            "not JSON": "{",
            "not an object": "[]\n",
            "another schema": json.dumps({"schema": "other", "milestone": "M0", "checks": []}),
            "no list of checks": json.dumps({"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": "M0"}),
            "not ASCII": json.dumps({"schema": workflow.ACCEPTANCE_SCHEMA, "note": chr(0xE9)}, ensure_ascii=False),
        }
        for label, text in documents.items():
            with self.subTest(label):
                self.write(self.REPORT, text)
                problems = workflow.acceptance_problems(self.root, "M0", self.REPORT)
                self.assertEqual(problems, [workflow.ACCEPTANCE_SHAPE])
        missing = workflow.acceptance_problems(self.root, "M0", "planning/evidence/none.json")
        self.assertEqual(missing, [workflow.ACCEPTANCE_SHAPE])

    def test_a_milestone_without_checks_in_the_test_plan_cannot_be_completed(self) -> None:
        code, _out, err = self.complete("M0", self.acceptance("M0", []))
        self.assertEqual(code, 2)
        self.assertIn("the test plan defines no check for M0", err)

    def test_a_milestone_waits_for_its_dependencies(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        code, _out, err = self.complete("M1", self.acceptance("M1", self.passed("T-OBJ-02", "T-OBJ-03")))
        self.assertEqual(code, 2)
        self.assertIn("M1 depends on M0, which is not complete", err)

    def test_a_check_added_after_completion_reopens_the_milestone_in_the_check(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        self.assertEqual(self.complete("M0", self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02")))[0], 0)
        run_cli(self.root, "status")
        self.assertEqual(self.check_output()[0], 0)
        self.write("planning/TEST_PLAN.md", self.PLAN + "| T-OBJ-04 | new | M0 | OBJ-01 |\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("M0 is marked complete but exit check T-OBJ-04 is missing from the acceptance report", out)
        run_cli(self.root, "milestone", "--id", "M0", "--status", "in_progress", "--summary", "Reopened")
        run_cli(self.root, "status")
        self.assertEqual(self.check_output()[0], 0)

    def test_evidence_changed_after_completion_reopens_the_milestone_in_the_check(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        self.assertEqual(self.complete("M0", self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02")))[0], 0)
        run_cli(self.root, "status")
        self.assertEqual(self.check_output()[0], 0)
        self.write(self.RUN, '{"result": "failed"}\n')
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  milestones", out)
        for identifier in ("T-OBJ-01", "T-OBJ-02"):
            problem = f"check {identifier} cites evidence that changed after it was recorded: {self.RUN}"
            self.assertIn(f"M0 is marked complete but {problem}", out)

    def test_an_unknown_milestone_is_refused(self) -> None:
        code, _out, err = run_cli(self.root, "milestone", "--id", "M9", "--status", "blocked", "--summary", "No such")
        self.assertEqual(code, 2)
        self.assertIn("unknown milestone: M9", err)

    def test_a_damaged_milestone_event_is_a_finding_not_a_traceback(self) -> None:
        forged = forge_event(self.root, "milestone", milestone={"id": ["M0"], "status": "complete"})
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{forged.name}: unknown milestone: ['M0']", out)
        self.assertIn(f"planning/events/{forged.name}: a milestone event needs a milestone id and a valid status", out)

    def test_the_status_file_stays_ascii_when_an_event_holds_a_state_that_is_not_ascii(self) -> None:
        forge_event(self.root, "milestone", milestone={"id": "M0", "status": "termin" + chr(0xE9)})
        code, out, err = run_cli(self.root, "status")
        self.assertEqual(code, 0, err)
        self.assertIn("| M0 | Planning | termin\\xe9 |", out)
        self.assertTrue((self.root / "planning" / "STATUS.md").read_bytes().isascii())
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("a milestone event needs a milestone id and a valid status", out)
        self.assertIn("PASS  status", out)

    def test_a_title_that_is_not_ascii_is_refused_and_the_status_file_survives(self) -> None:
        document = json.loads(json.dumps(MILESTONES))
        document["milestones"][0]["title"] = "Caf" + chr(0xE9)
        (self.root / "planning" / "milestones.json").write_text(json.dumps(document), encoding="ascii")
        status = self.root / "planning" / "STATUS.md"
        before = status.read_bytes()
        code, _out, err = run_cli(self.root, "status")
        self.assertEqual(code, 2)
        self.assertEqual(err, "error: milestone M0 has a title that is not ASCII\n")
        self.assertEqual(status.read_bytes(), before)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/milestones.json: milestone M0 has a title that is not ASCII", out)

    def test_invalid_milestone_files_are_reported_with_their_reason(self) -> None:
        schema = workflow.MILESTONE_SCHEMA
        broken: dict[str, object] = {
            f"planning/milestones.json must declare schema {schema}": {
                "schema": "other",
                "milestones": MILESTONES["milestones"],
            },
            "planning/milestones.json holds no milestones": {"schema": schema, "milestones": []},
            "a milestone entry is not an object": {"schema": schema, "milestones": ["M0"]},
            "invalid milestone id: 'X'": {"schema": schema, "milestones": [{"id": "X", "title": "T", "exit": ["e"]}]},
            "invalid milestone id: 'M\\u0661'": {
                "schema": schema,
                "milestones": [{"id": "M" + chr(0x661), "title": "T", "exit": ["e"]}],
            },
            "invalid milestone id: 'M1\\n'": {
                "schema": schema,
                "milestones": [{"id": "M1\n", "title": "T", "exit": ["e"]}],
            },
            "milestone M0 has no title": {"schema": schema, "milestones": [{"id": "M0", "title": " ", "exit": ["e"]}]},
            "milestone M0 has an invalid depends_on list": {
                "schema": schema,
                "milestones": [{"id": "M0", "title": "T", "depends_on": "M1", "exit": ["e"]}],
            },
            "milestone M0 has no exit criteria": {"schema": schema, "milestones": [{"id": "M0", "title": "T"}]},
            "milestone M0 depends on unknown milestone M5": {
                "schema": schema,
                "milestones": [{"id": "M0", "title": "T", "depends_on": ["M5"], "exit": ["e"]}],
            },
            "milestone M0 must be listed after its dependency M1": {
                "schema": schema,
                "milestones": [
                    {"id": "M0", "title": "T", "depends_on": ["M1"], "exit": ["e"]},
                    {"id": "M1", "title": "U", "depends_on": [], "exit": ["e"]},
                ],
            },
            "milestone ids are not unique": {
                "schema": schema,
                "milestones": [
                    {"id": "M0", "title": "T", "exit": ["e"]},
                    {"id": "M0", "title": "U", "exit": ["e"]},
                ],
            },
            "planning/milestones.json is not valid JSON in ASCII": "{",
        }
        for expected, document in broken.items():
            with self.subTest(expected):
                text = document if isinstance(document, str) else json.dumps(document)
                (self.root / "planning" / "milestones.json").write_text(text, encoding="ascii")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn("FAIL  milestones", out)
                self.assertIn(f"planning/milestones.json: {expected}\n", out)
                self.assertTrue(out.isascii())

    def test_the_latest_state_follows_the_chain_when_a_clock_ran_behind(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        with mock.patch.object(workflow, "utc_now", return_value=dt.datetime(2026, 11, 19, 10, 0, tzinfo=dt.UTC)):
            self.assertEqual(self.complete("M0", self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02")))[0], 0)
        (completion,) = event_files(self.root)
        # A reopen written later by a clock that runs behind: its name sorts first, its chain says later.
        moment = dt.datetime(2026, 11, 19, 9, 0, tzinfo=dt.UTC)
        reopen = forge_event(self.root, "milestone", at=moment, milestone={"id": "M0", "status": "in_progress"})
        self.assertEqual(load_event(reopen)["previous"], [completion.stem])
        self.assertLess(reopen.name, completion.name)
        self.assertEqual(workflow.milestone_status(self.root)["M0"], ("in_progress", reopen.stem))
        code, out, _err = run_cli(self.root, "status")
        self.assertIn(f"| M0 | Planning | in_progress | {reopen.stem} |", out)
        second = self.acceptance("M1", self.passed("T-OBJ-02", "T-OBJ-03"), name="acceptance-m1.json")
        code, _out, err = self.complete("M1", second)
        self.assertEqual(code, 2)
        self.assertIn("M1 depends on M0, which is not complete", err)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{reopen.name}: the event is not stamped later than its predecessor", out)

    def test_the_milestones_rule_judges_the_latest_state_along_the_chain(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        with mock.patch.object(workflow, "utc_now", return_value=dt.datetime(2026, 11, 19, 10, 0, tzinfo=dt.UTC)):
            self.assertEqual(self.complete("M0", self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02")))[0], 0)
        second = self.acceptance("M1", self.passed("T-OBJ-02", "T-OBJ-03"), name="acceptance-m1.json")
        with mock.patch.object(workflow, "utc_now", return_value=dt.datetime(2026, 11, 19, 10, 30, tzinfo=dt.UTC)):
            self.assertEqual(self.complete("M1", second)[0], 0)
        # M0 is reopened after M1 was completed, by a clock that runs behind both.
        moment = dt.datetime(2026, 11, 19, 9, 0, tzinfo=dt.UTC)
        forge_event(self.root, "milestone", at=moment, milestone={"id": "M0", "status": "in_progress"})
        run_cli(self.root, "status")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("M1 is marked complete but its dependency M0 is not complete", out)

    def test_the_chain_order_puts_every_event_after_the_events_it_names(self) -> None:
        def event(previous: list[str]) -> dict[str, Any]:
            return {"previous": previous}

        # Each event names the one written before it, by a clock that kept falling behind.
        first = "20261119T100000000000Z-note-aaaaaaaaaa"
        second = "20261119T090000000000Z-note-bbbbbbbbbb"
        third = "20261119T080000000000Z-note-cccccccccc"
        unreadable = "20261119T070000000000Z-note-dddddddddd"
        named: list[tuple[str, dict[str, Any] | None]] = [
            (f"{first}.json", event([])),
            (f"{second}.json", event([first])),
            (f"{third}.json", event([second])),
            (f"{unreadable}.json", None),
        ]
        events = sorted(named, key=lambda item: item[0])  # name order, as the ledger loads them
        order = [name.removesuffix(".json") for name, _event in workflow.chain_order(events)]
        self.assertEqual(order, [unreadable, first, second, third])
        looped = [(f"{first}.json", event([second])), (f"{second}.json", event([first]))]
        self.assertEqual(workflow.chain_order(looped), looped)

    def test_a_file_cited_by_an_earlier_completion_stays_pinned_after_a_reopen(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        self.assertEqual(self.complete("M0", self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02")))[0], 0)
        run_cli(self.root, "milestone", "--id", "M0", "--status", "in_progress", "--summary", "Reopened")
        run_cli(self.root, "status")
        self.assertEqual(self.check_output()[0], 0)
        self.write(self.RUN, '{"result": "failed"}\n')
        code, out = self.check_output()
        self.assertEqual(code, 1)
        expected = f"the acceptance report {self.REPORT} cites a file that changed after it was recorded: {self.RUN}"
        self.assertIn(f"FAIL  evidence\n      planning/events/{event_files(self.root)[0].name}: {expected}\n", out)
        self.assertIn("PASS  milestones\n", out)

    def test_a_refused_completion_prints_no_settled_line(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        report = self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02"))
        arguments = ["milestone", "--id", "M0", "--status", "complete", "--evidence", report]
        code, out, err = run_cli(self.root, *arguments, "--summary", "caf" + chr(0xE9))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("error: the summary is not ASCII", err)
        first = self.record("First")
        # Refused only when the event is written, after the report was judged: still nothing is printed.
        with mock.patch.object(workflow, "utc_now", return_value=stamp_moment(first)):
            code, out, err = run_cli(self.root, *arguments, "--summary", "Done")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("which is not later than the ledger tip", err)
        self.assertEqual(event_files(self.root), [first])

    def test_the_same_report_named_twice_counts_once(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        report = self.acceptance("M0", self.passed("T-OBJ-01", "T-OBJ-02"))
        code, out, err = self.complete("M0", report, self.REPORT)
        self.assertEqual(code, 0, err)
        self.assertIn("M0: 2 exit checks settled; 0 waived by decision", out)
        (event,) = event_files(self.root)
        self.assertEqual([entry["path"] for entry in load_event(event)["evidence"]], [self.REPORT])
        run_cli(self.root, "status")
        self.assertEqual(self.check_output()[0], 0)

    def test_a_waiver_names_its_decision_exactly(self) -> None:
        self.write("planning/TEST_PLAN.md", self.PLAN)
        self.write("planning/decisions/0001-example.md", decision_text("0001", "accepted"))
        self.write("planning/README.md", "# Planning\n\n[0001](decisions/0001-example.md)\n")
        waived: dict[str, object] = {"id": "T-OBJ-02", "status": "waived", "decision": "ADR 0001\n"}
        code, _out, err = self.complete("M0", self.acceptance("M0", [*self.passed("T-OBJ-01"), waived]))
        self.assertEqual(code, 2)
        self.assertIn("check T-OBJ-02 is waived without an accepted decision record", err)
        self.assertEqual(event_files(self.root), [])


class CheckCommandTests(TreeCase):
    def test_check_is_read_only_by_default(self) -> None:
        before = snapshot(self.root)
        for flags in ((), ("--no-record",)):
            self.assertEqual(run_cli(self.root, "check", *flags)[0], 0)
        self.assertEqual(snapshot(self.root), before)

    def test_check_record_stores_a_report_and_an_event(self) -> None:
        code, out, _err = run_cli(self.root, "check", "--record")
        self.assertEqual(code, 0, out)
        (event_path,) = event_files(self.root)
        event = json.loads(event_path.read_text(encoding="ascii"))
        self.assertEqual(event["kind"], "check")
        (entry,) = event["evidence"]
        report = json.loads((self.root / entry["path"]).read_text(encoding="ascii"))
        self.assertEqual(report["schema"], workflow.REPORT_SCHEMA)
        self.assertTrue(report["passed"])
        self.assertEqual([item["rule"] for item in report["rules"]], [name for name, _rule in workflow.RULES])
        self.assertEqual(self.check_output()[0], 0)

    def test_a_failing_check_is_recorded_as_failed(self) -> None:
        (self.root / "AGENTS.md").unlink()
        code, _out, _err = run_cli(self.root, "check", "--record")
        self.assertEqual(code, 1)
        event = json.loads(event_files(self.root)[0].read_text(encoding="ascii"))
        self.assertIn("failed 1 of", event["summary"])

    def test_record_cannot_be_combined_with_no_record_or_staged(self) -> None:
        for flag in ("--no-record", "--staged"):
            with self.subTest(flag):
                code, _out, err = run_cli(self.root, "check", "--record", flag)
                self.assertEqual(code, 2)
                self.assertIn("cannot be combined", err)

    def test_staged_needs_a_git_work_tree(self) -> None:
        code, _out, err = run_cli(self.root, "check", "--staged")
        self.assertEqual(code, 2)
        self.assertIn("--staged needs a Git work tree", err)

    def test_a_check_report_that_cannot_be_pinned_is_not_kept(self) -> None:
        # The report the tool writes is clean; a refusal of its content is simulated.
        with mock.patch.object(workflow, "content_problems", return_value=[("ascii", "non-ASCII byte on line 1")]):
            code, _out, err = run_cli(self.root, "check", "--record")
        self.assertEqual(code, 2)
        self.assertRegex(
            err,
            r"^error: evidence would fail the check \(ascii: non-ASCII byte on line 1\); fix it first: "
            r"planning/evidence/check-\d{8}T\d{12}Z\.json; the check report was not kept\n$",
        )
        self.assertEqual(list((self.root / "planning" / "evidence").iterdir()), [])
        self.assertEqual(event_files(self.root), [])

    def test_a_check_report_is_written_whole_or_not_at_all_and_never_over_another(self) -> None:
        evidence = self.root / "planning" / "evidence"
        with mock.patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            code, _out, err = run_cli(self.root, "check", "--record")
        self.assertEqual(code, 2)
        expected = "error: the check report could not be written (No space left on device); nothing was recorded\n"
        self.assertEqual(err, expected)
        self.assertEqual(list(evidence.iterdir()), [])
        self.assertEqual(event_files(self.root), [])
        moment = dt.datetime(2026, 11, 19, 7, 0, tzinfo=dt.UTC)
        existing = evidence / f"check-{moment.strftime(workflow.STAMP_FORMAT)}.json"
        existing.write_text("{}\n", encoding="ascii")
        with mock.patch.object(workflow, "utc_now", return_value=moment):
            code, _out, err = run_cli(self.root, "check", "--record")
        self.assertEqual(code, 2)
        relative = f"planning/evidence/{existing.name}"
        self.assertEqual(err, f"error: a check report named {relative} exists already and is never overwritten\n")
        self.assertEqual(existing.read_text(encoding="ascii"), "{}\n")
        self.assertEqual(list(evidence.iterdir()), [existing])
        self.assertEqual(event_files(self.root), [])


class RobustnessTests(TreeCase):
    """A refusal is one line and exit status 2, a defect in a file is a finding; neither is a traceback."""

    def test_an_unreadable_file_is_a_finding_of_every_rule_that_needs_it(self) -> None:
        self.lock(self.write("config/a.json", "{}\n"))
        self.lock(self.write("config/b.json", "{}\n"))
        self.write("config/c.json", json.dumps({"dash": chr(0x2014)}, ensure_ascii=False) + "\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        unreadable = "".join(f"      config/{name}.json: cannot be read: Permission denied\n" for name in "ab")
        for rule in ("ascii", "secrets", "independence", "json"):
            self.assertIn(f"FAIL  {rule}\n{unreadable}", out)
        # A rule goes on with the next file after one that it could not read.
        self.assertIn(f"{unreadable}      config/c.json: non-ASCII byte on line 1\n", out)
        self.assertIn(f"{len(workflow.RULES) - 4} of {len(workflow.RULES)} rules passed", out)

    def test_an_unreadable_record_is_a_finding_and_the_next_record_is_still_judged(self) -> None:
        links = "[0001](decisions/0001-example.md) [0002](decisions/0002-example.md)"
        self.write("planning/README.md", f"# Planning\n\n{links}\n")
        self.lock(self.write("planning/decisions/0001-example.md", decision_text("0001")))
        self.write("planning/decisions/0002-example.md", decision_text("0002", "pending"))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        first = "      planning/decisions/0001-example.md: cannot be read: Permission denied\n"
        second = f"      planning/decisions/0002-example.md: {workflow.STATUS_MESSAGE}\n"
        self.assertIn(f"FAIL  records\n{first}{second}", out)

    def test_a_file_that_stops_one_rule_is_its_finding_and_the_other_rules_still_run(self) -> None:
        self.lock(self.root / "planning" / "STATUS.md")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  status\n      planning/STATUS.md: cannot be read: Permission denied\n", out)
        self.assertIn("PASS  records\n", out)
        self.assertIn(f"{len(workflow.RULES) - 3} of {len(workflow.RULES)} rules passed", out)

    def test_an_unreadable_register_ends_the_trace_with_one_line(self) -> None:
        self.lock(self.write("planning/REQUIREMENTS.md", TraceTests.REQUIREMENTS))
        code, out, err = run_cli(self.root, "trace")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "error: Permission denied: planning/REQUIREMENTS.md\n")

    def test_a_status_file_that_cannot_be_written_ends_the_command_with_one_line(self) -> None:
        status = self.root / "planning" / "STATUS.md"
        status.unlink()
        status.mkdir()
        code, _out, err = run_cli(self.root, "status")
        self.assertEqual(code, 2)
        self.assertEqual(err, "error: Is a directory: planning/STATUS.md\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/STATUS.md: missing; run the status command", out)

    def test_an_interrupted_status_write_keeps_the_old_page_and_leaves_no_temporary_file(self) -> None:
        status = self.root / "planning" / "STATUS.md"
        before = status.read_bytes()
        run_cli(self.root, "milestone", "--id", "M0", "--status", "in_progress", "--summary", "Started")
        with mock.patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            code, out, err = run_cli(self.root, "status")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "error: No space left on device: planning/STATUS.md\n")
        self.assertEqual(status.read_bytes(), before)
        self.assertEqual([path.name for path in status.parent.iterdir() if path.name.startswith(".")], [])
        self.assertEqual(run_cli(self.root, "status")[0], 0)
        self.assertEqual(self.check_output()[0], 0)

    def test_a_directory_that_cannot_be_listed_is_a_finding_in_a_plain_copy(self) -> None:
        hidden = self.write("docs/private/settings.txt", f"value = {credential_samples()['tavily api key']}\n").parent
        hidden.chmod(0)
        self.addCleanup(hidden.chmod, 0o755)
        with contextlib.suppress(OSError):
            list(hidden.iterdir())
            self.skipTest("this user can list a directory that has no permissions")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        finding = "docs/private: cannot be listed: Permission denied; no rule can read the files inside it"
        self.assertIn(f"FAIL  layout\n      {finding}\n", out)
        self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)

    def test_a_directory_that_can_be_listed_but_not_searched_is_a_finding_in_a_plain_copy(self) -> None:
        # Mode r--: its names can be read, but no entry behind them can be examined or opened.
        hidden = self.write("docs/private/settings.txt", f"value = {credential_samples()['tavily api key']}\n").parent
        self.write("docs/private/sub/more.txt", "plain\n")
        hidden.chmod(0o444)
        self.addCleanup(hidden.chmod, 0o755)
        with contextlib.suppress(OSError):
            (hidden / "settings.txt").lstat()
            self.skipTest("this user can search a directory that has no search permission")
        code, out, err = run_cli(self.root, "check")
        self.assertEqual((code, err), (1, ""), out)
        finding = "docs/private: cannot be searched: Permission denied; no rule can read the files inside it"
        self.assertIn(f"FAIL  layout\n      {finding}\n", out)
        self.assertNotIn("docs/private/", out)
        self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)

    def test_a_directory_that_holds_only_a_subdirectory_and_cannot_be_searched_is_named_itself(self) -> None:
        hidden = self.root / "docs" / "private"
        self.write("docs/private/sub/settings.txt", f"value = {credential_samples()['tavily api key']}\n")
        hidden.chmod(0o444)
        self.addCleanup(hidden.chmod, 0o755)
        with contextlib.suppress(OSError):
            (hidden / "sub").lstat()
            self.skipTest("this user can search a directory that has no search permission")
        code, out, err = run_cli(self.root, "check")
        self.assertEqual((code, err), (1, ""), out)
        finding = "docs/private: cannot be searched: Permission denied; no rule can read the files inside it"
        self.assertIn(f"FAIL  layout\n      {finding}\n", out)
        self.assertNotIn("docs/private/", out)

    def test_a_directory_that_cannot_be_searched_is_found_on_every_interpreter(self) -> None:
        # From Python 3.14 on, Path.is_file() and Path.is_symlink() answer False where they raised before;
        # the check examines each entry with os.lstat, which raises on every interpreter.
        hidden = self.write("docs/private/settings.txt", f"value = {credential_samples()['tavily api key']}\n").parent
        self.write("docs/private/sub/more.txt", "plain\n")
        with entries_that_cannot_be_examined(hidden):
            self.assertFalse((hidden / "settings.txt").is_file())
            code, out, err = run_cli(self.root, "check")
        self.assertEqual((code, err), (1, ""), out)
        finding = "docs/private: cannot be searched: Permission denied; no rule can read the files inside it"
        self.assertIn(f"FAIL  layout\n      {finding}\n", out)
        self.assertNotIn("docs/private/", out)
        self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)

    def test_only_a_missing_entry_is_skipped_and_every_other_error_names_its_directory(self) -> None:
        hidden = self.write("docs/private/settings.txt", "plain\n").parent
        for error in (errno.ENOENT, errno.ENOTDIR, errno.EACCES, errno.ELOOP, errno.EIO):
            with self.subTest(errno.errorcode[error]), entries_that_cannot_be_examined(hidden, error):
                code, out, err = run_cli(self.root, "check")
                if error in workflow.MISSING_PATH:
                    self.assertFalse(workflow._is_candidate(hidden / "settings.txt"))
                    self.assertEqual((code, err), (0, ""), out)
                    continue
                with self.assertRaises(OSError) as raised:
                    workflow._is_candidate(hidden / "settings.txt")
                self.assertEqual(raised.exception.errno, error)
                finding = (
                    f"docs/private: cannot be searched: {os.strerror(error)}; no rule can read the files inside it"
                )
                self.assertEqual((code, err), (1, ""), out)
                self.assertIn(f"FAIL  layout\n      {finding}\n", out)

    def test_a_directory_without_milestones_is_refused_before_anything_is_written(self) -> None:
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        marker = self.base / "the-command-ran.txt"
        script = f"import pathlib; pathlib.Path({str(marker)!r}).write_text('x')"
        commands = (
            ("record", "--kind", "note", "--summary", "x"),
            ("run", "--label", "x", "--", sys.executable, "-c", script),
            ("check", "--record"),
        )
        for command in commands:
            with self.subTest(command[0]):
                code, _out, err = run_cli(elsewhere, *command)
                self.assertEqual(code, 2)
                expected = f"error: not an assignment directory, as it has no planning/milestones.json: {elsewhere}\n"
                self.assertEqual(err, expected)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertFalse(marker.exists(), "the command ran although its result could not be recorded")

    def test_a_missing_assignment_directory_is_refused_and_not_created(self) -> None:
        missing = self.base / "nowhere"
        commands = (
            ("check",),
            ("status",),
            ("trace",),
            ("record", "--kind", "note", "--summary", "x"),
            ("run", "--label", "x", "--", sys.executable, "-c", "pass"),
        )
        for command in commands:
            with self.subTest(command[0]):
                code, _out, err = run_cli(missing, *command)
                self.assertEqual(code, 2)
                self.assertEqual(err, f"error: no such assignment directory: {missing}\n")
        self.assertFalse(missing.exists())

    def test_json_that_is_not_ascii_is_reported(self) -> None:
        event = self.record("Original wording")
        event.write_text(event.read_text(encoding="ascii").replace("Original", "Caf" + chr(0xE9)), encoding="utf-8")
        text = json.dumps(MILESTONES).replace("Planning", "Caf" + chr(0xE9))
        (self.root / "planning" / "milestones.json").write_text(text, encoding="utf-8")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{event.name}: the file is not a JSON object in ASCII", out)
        self.assertIn("planning/milestones.json: planning/milestones.json is not valid JSON in ASCII", out)
        code, _out, err = run_cli(self.root, "status")
        self.assertEqual((code, err), (2, "error: planning/milestones.json is not valid JSON in ASCII\n"))

    def test_json_that_the_parser_gives_up_on_is_a_finding(self) -> None:
        # How deep a document may nest before the parser raises RecursionError depends on the
        # interpreter, so the parser is replaced by one that gives up on every document.
        self.write("planning/evidence/deep.json", "[[[]]]\n")
        self.record("First")
        with mock.patch.object(json, "loads", side_effect=RecursionError("nested too deeply")):
            code, out = self.check_output()
            status = run_cli(self.root, "status")
        self.assertEqual(code, 1)
        self.assertIn("planning/evidence/deep.json: not valid JSON: RecursionError", out)
        self.assertIn("planning/milestones.json: planning/milestones.json is not valid JSON in ASCII", out)
        self.assertIn("the file is not a JSON object in ASCII", out)
        self.assertEqual(status, (2, "", "error: planning/milestones.json is not valid JSON in ASCII\n"))


class GitTreeTests(GitCase):
    """Rules that ask Git about the working tree."""

    def test_a_tracked_file_that_an_ignore_rule_excludes_is_reported(self) -> None:
        self.write(".gitignore", "local-notes.txt\n")
        self.write("local-notes.txt", "x\n")
        self.git("add", ".gitignore")
        self.git("add", "--force", "local-notes.txt")
        for label, (code, out) in {"working tree": self.check_output(), "index": self.staged_output()}.items():
            with self.subTest(label):
                self.assertEqual(code, 1)
                self.assertIn("local-notes.txt: tracked although an ignore rule excludes it", out)

    def test_every_symbolic_link_is_reported_in_a_git_work_tree(self) -> None:
        links = self.three_links()
        for label in ("untracked", "tracked"):
            with self.subTest(label):
                code, out = self.check_output()
                self.assertEqual(code, 1)
                for relative in links:
                    self.assertIn(f"{relative}: symbolic links are not allowed", out)
                self.assertNotIn("cannot be read", out)
                self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)
            self.git("add", "-A")

    def test_a_path_that_is_not_ascii_is_reported_from_the_working_tree_and_from_the_index(self) -> None:
        try:
            self.write("docs/caf" + chr(0xE9) + ".md", "plain text\n")
        except (OSError, UnicodeError):
            self.skipTest("this file system does not store the name")
        outputs = {"untracked": self.check_output()}
        self.git("add", "-A")
        outputs["tracked"] = self.check_output()
        outputs["staged"] = self.staged_output()
        for label, (code, out) in outputs.items():
            with self.subTest(label):
                self.assertEqual(code, 1)
                self.assertIn("FAIL  ascii\n      'docs/", out)
                self.assertIn(": the path is not ASCII", out)
                self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)
                self.assertTrue(out.isascii())

    def test_evidence_that_git_ignores_is_refused(self) -> None:
        self.write(".gitignore", "*.log\n")
        untracked = self.write("planning/evidence/run.log", "x\n")
        tracked = self.write("planning/evidence/kept.log", "x\n")
        self.git("add", "--force", "planning/evidence/kept.log")
        for path in (untracked, tracked):
            with self.subTest(path.name):
                code, _out, err = run_cli(
                    self.root, "record", "--kind", "note", "--summary", "A log", "--evidence", str(path)
                )
                self.assertEqual(code, 2)
                self.assertEqual(err, f"error: evidence is ignored by Git, so a commit would not carry it: {path}\n")
        self.assertEqual(event_files(self.root), [])
        self.record("A report", str(self.write("planning/evidence/report.json", "{}\n")))

    def test_recording_an_event_does_not_rewrite_the_index(self) -> None:
        self.commit_all()
        readme = self.root / "README.md"
        later = readme.stat().st_mtime + 100
        os.utime(readme, (later, later))
        index = self.repository / ".git" / "index"
        before = index.read_bytes()
        self.record("First")
        self.assertEqual(index.read_bytes(), before)

    def test_check_changes_nothing_in_the_repository_not_even_the_index(self) -> None:
        event = self.record("First")
        self.commit_all()
        # A new modification time makes Git compare the content again; an ordinary
        # query would then refresh the index file as a side effect.
        later = event.stat().st_mtime + 100
        os.utime(event, (later, later))
        before = snapshot(self.repository)
        self.assertIn(".git/index", before)
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        self.assertEqual(snapshot(self.repository), before)

    def test_evidence_that_git_ignores_is_reported_by_the_check(self) -> None:
        self.write(".gitignore", "*.log\n")
        log = self.write("planning/evidence/run.log", "x\n")
        forged = forge_event(self.root, evidence=[digest_entry(log, self.root)])
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{forged.name}: {workflow.IGNORED_EVIDENCE}: planning/evidence/run.log\n", out)

    def test_a_check_report_and_its_event_record_the_same_git_state(self) -> None:
        # The state is taken once, before the report exists: the report file would make a second reading dirty.
        self.commit_all()
        code, out, err = run_cli(self.root, "check", "--record")
        self.assertEqual(code, 0, out + err)
        (event_path,) = event_files(self.root)
        event = load_event(event_path)
        report = json.loads((self.root / event["evidence"][0]["path"]).read_text(encoding="ascii"))
        self.assertEqual(report["git"], event["git"])
        self.assertIs(event["git"]["dirty"], False)
        self.assertEqual(event["git"]["revision"], self.git("rev-parse", "HEAD").strip())

    def test_a_check_report_that_git_ignores_is_not_kept_and_its_path_is_relative(self) -> None:
        self.write(".gitignore", "planning/evidence/check-*.json\n")
        code, _out, err = run_cli(self.root, "check", "--record")
        self.assertEqual(code, 2)
        self.assertRegex(
            err,
            rf"^error: {workflow.IGNORED_EVIDENCE}: planning/evidence/check-\d{{8}}T\d{{12}}Z\.json; "
            r"the check report was not kept\n$",
        )
        self.assertNotIn(str(self.base), err)
        self.assertEqual(list((self.root / "planning" / "evidence").iterdir()), [])
        self.assertEqual(event_files(self.root), [])

    def test_a_nested_repository_or_submodule_is_reported(self) -> None:
        nested = self.root / "vendor" / "tutorial"
        nested.mkdir(parents=True)
        (nested / "settings.txt").write_text(f"value = {credential_samples()['tavily api key']}\n", encoding="ascii")
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        for arguments in (["init", "--quiet"], ["add", "-A"], ["commit", "--quiet", "-m", "tutorial"]):
            subprocess.run(["git", "-C", str(nested), *identity, *arguments], check=True, capture_output=True)
        finding = (
            "vendor/tutorial: a nested repository or a submodule is not allowed: no rule can read the files inside it"
        )
        for label in ("untracked", "staged as a submodule"):
            with self.subTest(label):
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"FAIL  forbidden-files\n      {finding}\n", out)
            self.git("add", "vendor/tutorial")
        self.assertIn("160000", self.git("ls-files", "-s", "--", "vendor/tutorial"))

    def test_a_tracked_file_replaced_by_a_directory_is_not_a_nested_repository(self) -> None:
        # Git lists the tracked name and, apart, every file of the new directory, which the rules read.
        self.write("docs/guide", "one page\n")
        self.commit_all()
        (self.root / "docs" / "guide").unlink()
        self.write("docs/guide/part.md", "a dash " + chr(0x2014) + "\n")
        self.assertIn("docs/guide\0", self.git("ls-files", "-z", "--cached"))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertNotIn("nested repository", out)
        self.assertIn("PASS  forbidden-files\n", out)
        self.assertIn("FAIL  ascii\n      docs/guide/part.md: non-ASCII byte on line 1\n", out)
        self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)

    def test_a_nested_repository_that_replaced_a_tracked_file_is_reported(self) -> None:
        # Git lists only the tracked name: it never lists the files of a repository, so no rule could read them.
        self.write("docs/guide", "one page\n")
        self.commit_all()
        guide = self.root / "docs" / "guide"
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        variants = {
            "with a commit": [["init", "--quiet"], ["add", "-A"], ["commit", "--quiet", "-m", "inner"]],
            "without a commit": [["init", "--quiet"]],
            "with a .git file": [["init", "--quiet", f"--separate-git-dir={self.base / 'separate.git'}"]],
        }
        finding = "docs/guide: a nested repository or a submodule is not allowed: no rule can read the files inside it"
        for label, commands in variants.items():
            with self.subTest(label):
                if guide.is_dir():
                    shutil.rmtree(guide)
                else:
                    guide.unlink()
                guide.mkdir()
                sample = credential_samples()["tavily api key"]
                (guide / "settings.txt").write_text(f"value = {sample}\n", encoding="ascii")
                for arguments in commands:
                    subprocess.run(["git", "-C", str(guide), *identity, *arguments], check=True, capture_output=True)
                listing = self.git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
                self.assertIn("docs/guide\0", listing)
                self.assertNotIn("docs/guide/", listing)
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"FAIL  forbidden-files\n      {finding}\n", out)
                self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)

    def test_a_directory_that_replaced_a_tracked_file_and_cannot_be_searched_is_a_finding(self) -> None:
        self.write("docs/guide", "one page\n")
        self.commit_all()
        (self.root / "docs" / "guide").unlink()
        guide = self.write("docs/guide/settings.txt", f"value = {credential_samples()['tavily api key']}\n").parent
        finding = "docs/guide: cannot be searched: Permission denied; no rule can read the files inside it"
        with self.subTest("mode 000"):
            guide.chmod(0)
            self.addCleanup(guide.chmod, 0o755)
            try:
                with contextlib.suppress(OSError):
                    (guide / "settings.txt").lstat()
                    self.skipTest("this user can search a directory that has no search permission")
                code, out, err = run_cli(self.root, "check")
                self.assertEqual((code, err), (1, ""), out)
                self.assertIn(f"FAIL  layout\n      {finding}\n", out)
                self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)
            finally:
                guide.chmod(0o755)
        with self.subTest("on every interpreter"), entries_that_cannot_be_examined(guide):
            code, out, err = run_cli(self.root, "check")
            self.assertEqual((code, err), (1, ""), out)
            self.assertIn(f"FAIL  layout\n      {finding}\n", out)
            self.assertNotIn("nested repository", out)

    def test_a_tracked_file_whose_directory_cannot_be_searched_is_found_on_every_interpreter(self) -> None:
        hidden = self.write("docs/private/settings.txt", "plain\n").parent
        self.commit_all()
        with entries_that_cannot_be_examined(hidden):
            code, out, err = run_cli(self.root, "check")
        self.assertEqual((code, err), (1, ""), out)
        finding = "docs/private: cannot be searched: Permission denied; no rule can read the files inside it"
        self.assertIn(f"FAIL  layout\n      {finding}\n", out)
        self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)

    def test_a_tracked_file_that_is_gone_from_the_working_tree_is_skipped_without_a_finding(self) -> None:
        # ENOENT: the file was deleted. ENOTDIR: the directory that held it is now a file.
        self.write("docs/deleted.md", "text\n")
        self.write("docs/guide/part.md", "text\n")
        self.commit_all()
        (self.root / "docs" / "deleted.md").unlink()
        shutil.rmtree(self.root / "docs" / "guide")
        self.write("docs/guide", "now a file\n")
        listing = self.git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
        self.assertIn("docs/deleted.md\0", listing)
        self.assertIn("docs/guide/part.md\0", listing)
        code, out, err = run_cli(self.root, "check")
        self.assertEqual((code, err), (0, ""), out)
        self.assertNotIn("cannot be", out)

    def test_a_tracked_file_in_a_directory_that_cannot_be_searched_is_a_finding(self) -> None:
        hidden = self.write("docs/private/settings.txt", "plain\n").parent
        self.commit_all()
        self.addCleanup(hidden.chmod, 0o755)
        finding = "docs/private: cannot be searched: Permission denied; no rule can read the files inside it"
        for mode in (0o000, 0o444):
            with self.subTest(f"mode {mode:03o}"):
                hidden.chmod(mode)
                with contextlib.suppress(OSError):
                    (hidden / "settings.txt").lstat()
                    self.skipTest("this user can search a directory that has no search permission")
                code, out, err = run_cli(self.root, "check")
                self.assertEqual((code, err), (1, ""), out)
                self.assertIn(f"FAIL  layout\n      {finding}\n", out)
                self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)
                hidden.chmod(0o755)
        self.assertEqual(self.check_output()[0], 0)

    def test_an_untracked_directory_that_git_cannot_open_is_a_finding(self) -> None:
        assert_untracked_unopened_directories_are_named_once(self)

    def test_an_untracked_directory_whose_name_holds_a_line_separator_is_a_finding(self) -> None:
        # str.splitlines would break Git's warning at U+2028; the tool splits at line feeds only (ADR 0030).
        private = self.root / "docs" / ("a" + chr(0x2028) + "b")
        private.mkdir(parents=True)
        (private / "settings.txt").write_text("plain\n", encoding="ascii")
        private.chmod(0o000)
        self.addCleanup(private.chmod, 0o755)
        with contextlib.suppress(OSError):
            (private / "settings.txt").lstat()
            self.skipTest("this user can search a directory that has no search permission")
        code, out, err = run_cli(self.root, "check")
        self.assertEqual((code, err), (1, ""), out)
        self.assertIn("cannot be listed: Permission denied", out)

    def test_a_scanner_ignore_file_that_an_ignore_rule_hides_is_still_reported(self) -> None:
        self.write(".gitleaksignore", "fingerprint\n")
        exclude = self.repository / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(".gitleaksignore\n", encoding="ascii")
        self.assertNotIn(".gitleaksignore", self.git("ls-files", "--others", "--exclude-standard"))
        code, out = self.check_output()
        self.assertEqual(code, 1, out)
        self.assertIn(".gitleaksignore: a scanner ignore file must not exist", out)

    def test_the_assignment_ignores_a_temporary_file_and_the_check_still_names_it(self) -> None:
        self.write(".gitignore", (ASSIGNMENT_ROOT / ".gitignore").read_text(encoding="ascii"))
        leftover = "planning/.STATUS.md.0a1b2c3d4e5f.partial"
        self.write(leftover, "# Milestone status\n")
        self.assertEqual(self.git("check-ignore", "--", leftover).strip(), leftover)
        self.git("add", "-A")
        self.assertNotIn(".partial", self.git("ls-files"))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  ledger\n      {leftover}: {workflow.LEFTOVER_FILE}\n", out)
        code, out = self.staged_output()
        self.assertEqual(code, 0, out)  # a broad add left it out of the next commit

    def test_a_clone_that_converts_line_endings_passes_with_the_assignment_attributes(self) -> None:
        attributes = (ASSIGNMENT_ROOT / ".gitattributes").read_text(encoding="ascii")
        report = self.write("planning/evidence/report.md", "first line\nsecond line\n")
        self.record("Report", str(report))
        run_cli(self.root, "milestone", "--id", "M0", "--status", "in_progress", "--summary", "Started")
        run_cli(self.root, "status")
        for kept in (False, True):
            with self.subTest("with the attributes" if kept else "without the attributes"):
                if kept:
                    self.write(".gitattributes", attributes)
                self.commit_all()
                clone = self.base / f"clone-{kept}"
                command = ["git", "clone", "--quiet", "--config", "core.autocrlf=true", str(self.root), str(clone)]
                subprocess.run(command, check=True, capture_output=True)
                converted = b"\r\n" in (clone / "planning" / "evidence" / "report.md").read_bytes()
                code, out, _err = run_cli(clone, "check")
                if kept:
                    self.assertFalse(converted)
                    self.assertEqual(code, 0, out)
                else:
                    self.assertTrue(converted, "this Git did not convert line endings; the test shows nothing")
                    self.assertEqual(code, 1)
                    self.assertIn("referenced file changed after it was recorded: planning/evidence/report.md", out)
                    self.assertIn("planning/STATUS.md: stale; run the status command", out)


class GitLedgerTests(GitCase):
    """Inside Git the ledger rule compares the committed events with HEAD."""

    def test_new_events_and_a_repository_without_a_commit_pass(self) -> None:
        self.record("Before the first commit")
        self.assertEqual(self.check_output()[0], 0)
        self.commit_all()
        self.record("After the commit")
        code, out = self.check_output()
        self.assertEqual(code, 0, out)

    def test_a_deleted_committed_event_is_reported_even_when_it_is_the_tip(self) -> None:
        self.record("First")
        last = self.record("Second")
        self.commit_all()
        last.unlink()
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  ledger\n      planning/events/{last.name}: the committed event was deleted", out)

    def test_a_committed_event_changed_without_breaking_its_seal_is_reported(self) -> None:
        path = self.record("First")
        self.commit_all()
        path.write_text(path.read_text(encoding="ascii") + "\n", encoding="ascii")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertNotIn("the event was edited", out)
        self.assertIn(f"planning/events/{path.name}: the committed event was modified", out)

    def test_a_renamed_committed_event_is_reported(self) -> None:
        path = self.record("First")
        self.commit_all()
        moved = "planning/events/20200101T000000000000Z-note-0123456789.json"
        self.git("mv", f"planning/events/{path.name}", moved)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{path.name}: the committed event was renamed to {moved}", out)

    def test_a_committed_event_replaced_by_a_link_is_reported(self) -> None:
        path = self.record("First")
        self.commit_all()
        moved = self.base / path.name
        path.rename(moved)
        self.link(f"planning/events/{path.name}", str(moved))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{path.name}: symbolic links are not allowed", out)
        self.assertIn(f"planning/events/{path.name}: the committed event was modified", out)

    def test_a_placeholder_file_in_the_ledger_may_come_and_go(self) -> None:
        placeholder = self.write("planning/events/.gitkeep", "")
        self.commit_all()
        placeholder.unlink()
        self.record("First")
        code, out = self.check_output()
        self.assertEqual(code, 0, out)

    def test_removing_a_committed_file_that_holds_no_event_is_no_deletion(self) -> None:
        # Both files were committed by mistake; the check's remedy is to delete them.
        first = self.record("First")
        leftover = self.write(f"planning/events/.{first.name}.0a1b2c3d4e5f{workflow.PARTIAL_SUFFIX}", '{"sch')
        empty = self.write("planning/events/20261119T070000000000Z-note-0123456789.json", "")
        self.commit_all()
        base = self.git("rev-parse", "HEAD").strip()
        leftover.unlink()
        empty.unlink()
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        self.git("add", "-A")
        code, out = self.staged_output()
        self.assertEqual(code, 0, out)
        self.commit_all()
        code, out, err = run_cli(self.root, "check", "--base", base)
        self.assertEqual((code, err), (0, ""), out)
        self.assertNotIn("was deleted", out)
        # A committed event stays protected.
        first.unlink()
        code, out, _err = run_cli(self.root, "check", "--base", base)
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  ledger\n      planning/events/{first.name}: the committed event was deleted\n", out)

    def staged_pairing(self) -> list[str]:
        """The status, the source and the destination of the one staged change of the ledger that Git reports."""
        return self.git("diff", "--cached", "--name-status", "-M", "HEAD", "--", "planning/events").split()

    def test_removing_a_committed_file_that_holds_no_event_is_no_deletion_when_git_pairs_it_as_a_rename(self) -> None:
        leftover = "planning/events/20261119T070000000000Z-note-0123456789.json"
        first = self.record("First")
        # An empty committed file is removed while an empty placeholder is added: Git pairs the two exactly.
        self.write(leftover, "")
        self.commit_all()
        base = self.git("rev-parse", "HEAD").strip()
        (self.root / leftover).unlink()
        self.write("planning/events/.gitkeep", "")
        self.git("add", "-A")
        self.assertEqual(self.staged_pairing(), ["R100", leftover, "planning/events/.gitkeep"])
        code, out = self.staged_output()
        self.assertEqual(code, 0, out)
        self.commit_all()
        code, out, err = run_cli(self.root, "check", "--base", base)
        self.assertEqual((code, err), (0, ""), out)
        # The remedy for a truncated event file: delete it and record the event again. Git pairs the two by content.
        second = self.record("Second, recorded again after its file was cut short")
        text = second.read_text(encoding="ascii")
        second.unlink()
        self.write(leftover, "\n".join(text.splitlines()[:-2]) + "\n")
        self.commit_all()
        base = self.git("rev-parse", "HEAD").strip()
        (self.root / leftover).unlink()
        second.write_text(text, encoding="ascii")
        self.git("add", "-A")
        status, source, destination = self.staged_pairing()
        self.assertEqual((status[:1], source, destination), ("R", leftover, f"planning/events/{second.name}"))
        code, out = self.staged_output()
        self.assertEqual(code, 0, out)
        self.commit_all()
        code, out, err = run_cli(self.root, "check", "--base", base)
        self.assertEqual((code, err), (0, ""), out)
        self.assertNotIn("was renamed", out)
        # A committed event that Git pairs as a rename is still reported, by the staged check and against a base.
        base = self.git("rev-parse", "HEAD").strip()
        moved = "planning/events/20200101T000000000000Z-note-0123456789.json"
        self.git("mv", f"planning/events/{first.name}", moved)
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{first.name}: the committed event was renamed to {moved}\n", out)
        self.commit_all()
        code, out, _err = run_cli(self.root, "check", "--base", base)
        self.assertEqual(code, 1)
        subject = f"the event committed at the base {base[:12]}"
        self.assertIn(f"planning/events/{first.name}: {subject} was renamed to {moved}\n", out)

    def test_each_check_compares_its_own_tree_with_the_last_commit(self) -> None:
        path = self.record("First")
        self.commit_all()
        original = path.read_bytes()
        finding = f"planning/events/{path.name}: the committed event was modified"
        # Changed in the index only: the working tree still equals the commit.
        path.write_bytes(original + b"\n")
        self.git("add", "-A")
        path.write_bytes(original)
        self.assertEqual(self.check_output()[0], 0)
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn(finding, out)
        # Changed in the working tree only: the next commit would not carry the change.
        self.git("reset", "--quiet")
        path.write_bytes(original + b"\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(finding, out)
        code, out = self.staged_output()
        self.assertEqual(code, 0, out)

    def test_a_committed_event_deleted_only_in_the_index_is_found_by_the_staged_check(self) -> None:
        self.record("First")
        last = self.record("Second")
        self.commit_all()
        self.git("rm", "--quiet", "--cached", f"planning/events/{last.name}")
        self.assertTrue(last.is_file())
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{last.name}: the committed event was deleted", out)

    def test_a_commit_that_itself_deletes_or_changes_an_event_is_found_against_a_base(self) -> None:
        first = self.record("First")
        last = self.record("Second")
        self.commit_all()
        base = self.git("rev-parse", "HEAD").strip()
        first.write_bytes(first.read_bytes() + b"\n")  # outside the sealed object, so only Git can see it
        self.git("rm", "--quiet", f"planning/events/{last.name}")
        self.commit_all()
        code, out = self.check_output()
        self.assertEqual(code, 0, out)  # the last commit itself carries both changes
        subject = f"the event committed at the base {base[:12]}"
        for flags in ((), ("--staged",)):
            with self.subTest(flags):
                code, out, err = run_cli(self.root, "check", "--base", base, *flags)
                self.assertEqual((code, err), (1, ""))
                self.assertIn(f"base: the ledger is also compared with {base}, where HEAD and {base} meet\n", out)
                self.assertIn(f"FAIL  ledger\n      planning/events/{first.name}: {subject} was modified\n", out)
                self.assertIn(f"      planning/events/{last.name}: {subject} was deleted\n", out)

    def test_a_file_is_named_once_when_both_comparisons_find_it(self) -> None:
        self.record("First")
        last = self.record("Second")
        self.commit_all()
        last.unlink()
        code, out, _err = run_cli(self.root, "check", "--base", "HEAD")
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  ledger\n      planning/events/{last.name}: the committed event was deleted\n", out)
        self.assertEqual(out.count(f"planning/events/{last.name}:"), 1)

    def test_the_base_is_where_the_work_and_the_revision_meet(self) -> None:
        first = self.record("First")
        self.commit_all()
        start = self.git("rev-parse", "HEAD").strip()
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.git("branch", "trunk")
        self.git("checkout", "--quiet", "trunk")
        merged_later = self.record("Reached the trunk after the work forked from it")
        self.commit_all()
        self.git("checkout", "--quiet", branch)
        self.assertFalse(merged_later.exists())
        # An event that reached the revision after the fork is not a deletion by this work.
        code, out, err = run_cli(self.root, "check", "--base", "trunk")
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"base: the ledger is also compared with {start}, where HEAD and trunk meet\n", out)
        # An event of the commit where the two meet is still protected, even when it was the newest.
        self.git("rm", "--quiet", f"planning/events/{first.name}")
        self.commit_all()
        self.assertEqual(self.check_output()[0], 0)
        code, out, _err = run_cli(self.root, "check", "--base", "trunk")
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{first.name}: the event committed at the base {start[:12]} was deleted\n", out)

    def test_a_base_that_cannot_be_compared_is_refused_with_a_reason(self) -> None:
        self.record("First")
        self.commit_all()
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.git("checkout", "--quiet", "--orphan", "island")
        self.git("commit", "--quiet", "-m", "unrelated history")
        self.git("checkout", "--quiet", branch)
        cases = {
            "--base names no commit of this repository: no-such-branch": ["--base", "no-such-branch"],
            "--base names no commit: --output=report.txt": ["--base=--output=report.txt"],
            "HEAD and island have no commit in common, so --base has nothing to compare": ["--base", "island"],
        }
        for expected, arguments in cases.items():
            with self.subTest(expected):
                code, out, err = run_cli(self.root, "check", *arguments)
                self.assertEqual((code, out, err), (2, "", f"error: {expected}\n"))
        self.assertFalse((self.root / "report.txt").exists())

    def test_a_recorded_check_names_its_base(self) -> None:
        self.record("First")
        self.commit_all()
        base = self.git("rev-parse", "HEAD").strip()
        code, out, err = run_cli(self.root, "check", "--record", "--base", "HEAD")
        self.assertEqual(code, 0, out + err)
        (event_path,) = [path for path in event_files(self.root) if "-check-" in path.name]
        event = load_event(event_path)
        self.assertTrue(event["summary"].endswith(f"; ledger also compared with {base[:12]}"), event["summary"])
        report = json.loads((self.root / event["evidence"][0]["path"]).read_text(encoding="ascii"))
        self.assertEqual(report["base"], {"revision": "HEAD", "commit": base})


class NonUtf8NameTests(GitCase):
    """A Git name that is not valid UTF-8 never puts text that the strict JSON rule refuses into the ledger."""

    BRANCH = b"work\xff"

    def check_out_branch(self) -> None:
        """Commit the tree and switch to a new branch named BRANCH; skip where Git cannot hold that name."""
        self.commit_all()
        command = [b"git", b"-C", os.fsencode(self.repository), b"checkout", b"--quiet", b"-b", self.BRANCH]
        if subprocess.run(command, capture_output=True, check=False).returncode != 0:
            # A volume that needs UTF-8 file names cannot hold the branch as a file; a packed ref holds it as data.
            head = self.git("rev-parse", "HEAD").strip().encode("ascii")
            packed = b"# pack-refs with: peeled fully-peeled sorted \n" + head + b" refs/heads/" + self.BRANCH + b"\n"
            (self.repository / ".git" / "packed-refs").write_bytes(packed)
            (self.repository / ".git" / "HEAD").write_bytes(b"ref: refs/heads/" + self.BRANCH + b"\n")
        command = [b"git", b"-C", os.fsencode(self.repository), b"rev-parse", b"--abbrev-ref", b"HEAD"]
        if subprocess.run(command, capture_output=True, check=False).stdout.strip() != self.BRANCH:
            self.skipTest("this Git cannot hold a branch name that is not valid UTF-8")

    def test_a_branch_name_that_is_not_utf8_is_stored_with_a_backslash_escape(self) -> None:
        self.check_out_branch()
        event = self.record("On a branch whose name holds a byte that is not UTF-8")
        self.assertEqual(load_event(event)["git"]["branch"], "work\\xff")
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        code, out, err = run_cli(self.root, "check", "--record")
        self.assertEqual((code, err), (0, ""), out)
        (recorded,) = [path for path in event_files(self.root) if "-check-" in path.name]
        report = json.loads((self.root / load_event(recorded)["evidence"][0]["path"]).read_text(encoding="ascii"))
        self.assertEqual(report["git"], load_event(recorded)["git"])
        self.assertEqual(report["git"]["branch"], "work\\xff")
        code, out = self.check_output()
        self.assertEqual(code, 0, out)

    def test_a_base_that_is_not_utf8_is_refused_before_anything_is_written(self) -> None:
        # The revision names the existing branch, as the command line passes the byte 0xff: it is refused all the same.
        self.check_out_branch()
        revision = os.fsdecode(self.BRANCH)
        self.assertEqual(revision, "work" + chr(0xDCFF))
        before = snapshot(self.repository)
        refusal = (
            "error: --base is not valid UTF-8, so a check report could not store it: 'work\\udcff'; name the commit "
            "by its id instead\n"
        )
        for flags in ((), ("--record",)):
            with self.subTest(flags):
                self.assertEqual(run_cli(self.root, "check", "--base", revision, *flags), (2, "", refusal))
        self.assertEqual(snapshot(self.repository), before)
        # Valid UTF-8 outside ASCII is no reason to refuse; this one names no commit.
        code, out, err = run_cli(self.root, "check", "--base", "caf" + chr(0xE9))
        self.assertEqual((code, out, err), (2, "", "error: --base names no commit of this repository: 'caf\\xe9'\n"))


class StagedContentTests(GitCase):
    """check --staged judges the whole index, which is what the next commit will contain."""

    def test_a_fully_staged_tree_passes_every_rule(self) -> None:
        self.write("docs/empty.md", "")
        self.git("add", "-A")
        code, out = self.staged_output()
        self.assertEqual(code, 0, out)
        count = len(workflow.RULES)
        self.assertIn(f"{count} of {count} rules passed; 7 files in the index scanned", out)

    def test_a_credential_that_exists_only_in_the_index_is_found(self) -> None:
        sample = credential_samples()["tavily api key"]
        path = self.write("config/settings.txt", f"value = {sample}\n")
        self.git("add", "-A")
        path.write_text("value = removed\n", encoding="ascii")
        self.assertEqual(self.check_output()[0], 0)
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn("config/settings.txt: line 1 matches the pattern: tavily api key", out)
        self.assertIn("7 files in the index scanned", out)
        self.assertNotIn(sample, out)

    def test_an_event_edited_in_the_index_but_not_in_the_working_tree_is_found(self) -> None:
        path = self.record("Original wording")
        original = path.read_text(encoding="ascii")
        path.write_text(original.replace("Original", "Changed"), encoding="ascii")
        self.git("add", "-A")
        path.write_text(original, encoding="ascii")
        self.assertEqual(self.check_output()[0], 0)
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        expected = "the seal does not match the content; the event was edited"
        self.assertIn(f"FAIL  ledger\n      planning/events/{path.name}: {expected}", out)

    def test_a_required_file_deleted_only_in_the_index_is_found(self) -> None:
        self.commit_all()
        self.git("rm", "--quiet", "--cached", "README.md")
        self.assertTrue((self.root / "README.md").is_file())
        self.assertEqual(self.check_output()[0], 0)
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  layout\n      README.md: required file is missing", out)

    def test_an_event_staged_without_its_evidence_is_found(self) -> None:
        self.commit_all()
        evidence = self.write("planning/evidence/probe.json", "{}\n")
        self.record("Probe", str(evidence))
        self.git("add", "planning/events")
        self.assertEqual(self.check_output()[0], 0)
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  evidence", out)
        self.assertIn("referenced file is missing: planning/evidence/probe.json", out)

    def test_a_status_file_that_is_stale_in_the_index_is_found(self) -> None:
        self.commit_all()
        run_cli(self.root, "milestone", "--id", "M0", "--status", "in_progress", "--summary", "Started")
        run_cli(self.root, "status")
        self.git("add", "planning/events")
        self.assertEqual(self.check_output()[0], 0)
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/STATUS.md: stale; run the status command", out)

    def test_a_staged_symbolic_link_is_reported_as_a_link(self) -> None:
        links = self.three_links()
        self.git("add", "-A")
        for relative in links:
            (self.root / relative).unlink()
        self.assertEqual(self.check_output()[0], 0)
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        for relative in links:
            self.assertIn(f"{relative}: symbolic links are not allowed", out)
        self.assertNotIn("cannot be read", out)
        self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)

    def test_a_staged_link_is_exported_with_its_exact_target(self) -> None:
        # The layout rule follows the link, so it passes only when the exported target is exact.
        self.write("docs/real.md", "text\n")
        (self.root / "README.md").unlink()
        self.link("README.md", "docs/real.md")
        self.git("add", "-A")
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn("PASS  layout\n", out)
        self.assertIn("FAIL  forbidden-files\n      README.md: symbolic links are not allowed\n", out)

    def test_a_large_staged_file_is_exported_byte_for_byte(self) -> None:
        slides = self.root / "planning" / "evidence" / "slides.pdf"
        slides.write_bytes(bytes(range(256)) * (3 * 4096 + 1))
        self.assertGreater(slides.stat().st_size, 3 << 20)
        self.record("Slides", str(slides))
        self.git("add", "-A")
        code, out = self.staged_output()
        self.assertEqual(code, 0, out)

    def test_an_index_that_cannot_be_exported_is_refused_with_a_reason(self) -> None:
        self.git("add", "-A")
        blob = self.git("hash-object", "-w", "--stdin", data=b"x\n").strip()
        entries = {
            "error: the index holds a submodule entry, which --staged cannot check: vendor/lib\n": (
                f"160000 {'1' * 40} 0\tvendor/lib\n"
            ),
            "error: the index holds an unmerged entry; finish the merge first: notes.txt\n": (
                f"100644 {blob} 1\tnotes.txt\n100644 {blob} 2\tnotes.txt\n"
            ),
        }
        for expected, entry in entries.items():
            with self.subTest(expected):
                self.git("update-index", "--index-info", data=entry.encode("ascii"))
                code, out, err = run_cli(self.root, "check", "--staged")
                self.assertEqual((code, out, err), (2, "", expected))
                self.git("read-tree", "--empty")
                self.git("add", "-A")

    def test_an_index_whose_paths_collide_on_some_file_system_is_refused_and_nothing_leaves_the_export(self) -> None:
        self.git("add", "-A")
        outside = self.base / "outside"
        outside.mkdir()
        credential = f"value = {credential_samples()['tavily api key']}\n".encode("ascii")
        blobs = {
            name: self.git("hash-object", "-w", "--stdin", data=data).strip()
            for name, data in {
                "credential": credential,
                "clean": b"value = removed\n",
                "link": str(outside).encode(),
            }.items()
        }
        entries = {
            "Config.txt and config.txt": (
                f"100644 {blobs['credential']} 0\tConfig.txt\n100644 {blobs['clean']} 0\tconfig.txt\n"
            ),
            "Docs and docs": f"120000 {blobs['link']} 0\tDocs\n100644 {blobs['clean']} 0\tdocs/x.md\n",
        }
        for pair, entry in entries.items():
            with self.subTest(pair):
                self.git("update-index", "--index-info", data=entry.encode("ascii"))
                code, out, err = run_cli(self.root, "check", "--staged")
                expected = f"error: the index holds paths that differ only in letter case: {pair}"
                self.assertEqual((code, out, err), (2, "", f"{expected}, which --staged cannot export faithfully\n"))
                self.assertEqual(list(outside.iterdir()), [])
                self.git("read-tree", "--empty")
                self.git("add", "-A")
        self.assertEqual(self.staged_output()[0], 0)

    def test_the_staged_check_changes_nothing_in_the_repository(self) -> None:
        self.record("First")
        self.commit_all()
        self.write("config/settings.txt", "value = " + credential_samples()["tavily api key"] + "\n")
        for expected in (0, 1):
            with self.subTest(expected):
                before = snapshot(self.repository)
                self.assertIn(".git/index", before)
                code, out = self.staged_output()
                self.assertEqual(code, expected, out)
                self.assertEqual(snapshot(self.repository), before)
            self.git("add", "-A")


def assert_untracked_unopened_directories_are_named_once(case: GitCase) -> None:
    """git ls-files only warns about an untracked directory it cannot open and lists nothing inside it.

    The finding names the directory relative to the assignment, once, whether
    the assignment is the repository or a directory inside it (ADR 0030).
    """
    private = case.write("docs/private/sub/settings.txt", "plain\n").parent.parent
    case.addCleanup(private.chmod, 0o755)
    for mode, finding in (
        (0o444, "docs/private: cannot be searched: Permission denied"),
        (0o000, "docs/private: cannot be listed: Permission denied"),
    ):
        with case.subTest(f"mode {mode:03o}"):
            private.chmod(mode)
            with contextlib.suppress(OSError):
                (private / "sub").lstat()
                case.skipTest("this user can search a directory that has no search permission")
            code, out, err = run_cli(case.root, "check")
            case.assertEqual((code, err), (1, ""), out)
            case.assertIn(f"FAIL  layout\n      {finding}", out)
            case.assertEqual(out.count("docs/private"), 1, out)
            private.chmod(0o755)
    case.assertEqual(case.check_output()[0], 0)


class NestedAssignmentTests(GitCase):
    """The assignment directory is a subdirectory of the repository, as in a semester repository."""

    def repository_directory(self) -> Path:
        return self.base

    def test_an_untracked_directory_that_git_cannot_open_is_named_relative_to_the_assignment(self) -> None:
        assert_untracked_unopened_directories_are_named_once(self)

    def test_a_scanner_ignore_file_at_the_top_of_the_repository_is_reported(self) -> None:
        (self.base / ".gitleaksignore").write_text("fingerprint\n", encoding="ascii")
        code, out = self.check_output()
        self.assertEqual(code, 1, out)
        self.assertIn("../.gitleaksignore: a scanner ignore file must not exist", out)

    def test_the_staged_check_reads_the_index_of_the_assignment_directory_only(self) -> None:
        sample = credential_samples()["tavily api key"]
        (self.base / "outside.txt").write_text(f"value = {sample}\n", encoding="ascii")
        inside = self.write("config/settings.txt", f"value = {sample}\n")
        self.git("add", "-A")
        inside.write_text("value = removed\n", encoding="ascii")
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  secrets\n      config/settings.txt: line 1 matches the pattern: tavily api key", out)
        self.assertNotIn("outside.txt", out)
        count = len(workflow.RULES)
        self.assertIn(f"{count - 1} of {count} rules passed; 7 files in the index scanned", out)

    def test_a_clean_index_passes_and_nothing_in_the_repository_changes(self) -> None:
        self.record("First")
        self.commit_all()
        before = snapshot(self.repository)
        code, out = self.staged_output()
        self.assertEqual(code, 0, out)
        self.assertEqual(snapshot(self.repository), before)

    def test_committed_events_are_compared_with_paths_inside_the_assignment(self) -> None:
        last = self.record("First")
        self.commit_all()
        last.unlink()
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"      planning/events/{last.name}: the committed event was deleted", out)
        self.git("add", "-A")
        code, out = self.staged_output()
        self.assertEqual(code, 1)
        self.assertIn(f"      planning/events/{last.name}: the committed event was deleted", out)


class CitedEvidenceTests(GitCase):
    """A file that an acceptance report cites meets every rule that `record --evidence` applies."""

    def setUp(self) -> None:
        super().setUp()
        self.write("planning/REQUIREMENTS.md", MilestoneTests.REGISTER)
        self.write("planning/TEST_PLAN.md", MilestoneTests.PLAN.replace("M0, M1", "M0"))
        self.good = digest_entry(self.write("planning/evidence/run.json", "{}\n"), self.root)

    def report(self, cited: str, digest: str | None = None) -> str:
        """An acceptance report for M0 whose second check cites one file, by its current digest unless given."""
        entry = {"path": cited, "sha256": digest or workflow.sha256_file(self.root / cited)}
        checks = [
            {"id": "T-OBJ-01", "status": "pass", "evidence": [self.good]},
            {"id": "T-OBJ-02", "status": "pass", "evidence": [entry]},
        ]
        document = {"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": "M0", "checks": checks}
        return str(self.write("planning/evidence/acceptance.json", json.dumps(document) + "\n"))

    def complete(self, report: str) -> tuple[int, str, str]:
        return run_cli(
            self.root, "milestone", "--id", "M0", "--status", "complete", "--summary", "Done", "--evidence", report
        )

    def test_completion_refuses_a_cited_file_that_record_would_refuse(self) -> None:
        self.write(".gitignore", "*.log\n")
        self.write("planning/evidence/run.log", "x\n")
        self.write("planning/evidence/build/run.json", "{}\n")
        self.write("planning/evidence/credentials.json", "{}\n")
        self.link("planning/evidence/link.json", "../../README.md")
        cases = {
            "planning/evidence/run.log": workflow.IGNORED_EVIDENCE,
            "planning/evidence/build/run.json": UNDER_BUILD,
            "planning/evidence/credentials.json": "evidence has a forbidden file name (oauth or sign-in state)",
            "planning/evidence/link.json": "evidence is a symbolic link or lies under one",
        }
        for cited, refusal in cases.items():
            with self.subTest(cited):
                code, _out, err = self.complete(self.report(cited))
                self.assertEqual(code, 2)
                self.assertIn(f"GAP   check T-OBJ-02 cites a file that cannot be evidence ({refusal}): {cited}\n", err)
        self.assertEqual(event_files(self.root), [])

    def test_completion_refuses_a_cited_file_spelled_otherwise_than_its_directory_lists_it(self) -> None:
        self.write("planning/evidence/Probe.json", "{}\n")
        report = self.report("planning/evidence/Probe.json")
        with listed_in_lower_case("evidence"):
            code, _out, err = self.complete(report)
        self.assertEqual(code, 2)
        refusal = "evidence path is not spelled as the directory lists it"
        self.assertIn(
            f"check T-OBJ-02 cites a file that cannot be evidence ({refusal}): planning/evidence/Probe.json", err
        )
        self.assertEqual(event_files(self.root), [])

    def test_completion_refuses_a_cited_file_that_would_fail_the_check(self) -> None:
        cases = {
            "planning/evidence/dash.json": (
                json.dumps({"note": "a" + chr(0x2014) + "b"}, ensure_ascii=False) + "\n",
                "ascii: non-ASCII byte on line 1",
            ),
            "planning/evidence/nan.json": (
                '{"p95": NaN}\n',
                "json: not valid JSON: NaN and Infinity are not JSON numbers",
            ),
        }
        for cited, (text, problem) in cases.items():
            with self.subTest(cited):
                self.write(cited, text)
                code, _out, err = self.complete(self.report(cited))
                self.assertEqual(code, 2)
                self.assertIn(f"check T-OBJ-02 cites evidence that would fail the check ({problem}): {cited}\n", err)
        self.assertEqual(event_files(self.root), [])

    def test_the_check_judges_the_citations_of_a_completion_however_it_was_written(self) -> None:
        self.link("planning/evidence/link.json", "../../README.md")
        report = Path(self.report("planning/evidence/link.json"))
        completion = {"id": "M0", "status": "complete"}
        forge_event(self.root, "milestone", milestone=completion, evidence=[digest_entry(report, self.root)])
        run_cli(self.root, "status")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        refusal = "evidence is a symbolic link or lies under one"
        expected = f"M0 is marked complete but check T-OBJ-02 cites a file that cannot be evidence ({refusal})"
        self.assertIn(f"{expected}: planning/evidence/link.json\n", out)

    def test_a_cited_file_that_meets_every_rule_completes_the_milestone(self) -> None:
        code, out, err = self.complete(self.report("planning/evidence/run.json"))
        self.assertEqual(code, 0, err)
        self.assertIn("M0: 2 exit checks settled; 0 waived by decision", out)


class HygieneTests(TreeCase):
    def test_missing_required_files_are_reported(self) -> None:
        (self.root / "README.md").unlink()
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("README.md: required file is missing", out)

    def test_a_plain_copy_skips_the_directories_that_are_never_reviewed_and_nothing_else(self) -> None:
        dash = "a dash " + chr(0x2014) + "\n"
        for directory in ("node_modules/package", ".venv/lib", "src/app/build", "dist"):
            self.write(f"{directory}/notes.md", dash)
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        self.write("tools/build", dash)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("tools/build: non-ASCII byte on line 1", out)

    def test_a_non_ascii_file_is_reported_with_its_line(self) -> None:
        self.write("docs/note.md", "first line\nsecond line with " + chr(0x2014) + " a dash\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("docs/note.md: non-ASCII byte on line 2", out)

    def test_an_attribution_line_may_hold_the_long_dash_of_the_handout_format(self) -> None:
        dash = chr(0x2014)
        body = f"Adapted from https://example.com/docs/page#part {dash} the retry loop follows this example"
        lines = {
            "src/app/retry.py": f"def retry() -> None:\n    # {body}\n    return None\n",
            "src/app/schema.sql": f"-- {body}\nSELECT 1;\n",
            "src/app/static/app.js": f"// {body}\n",
            "src/app/static/app.css": f"/* {body} */\n",
            "src/app/templates/page.html": f"<!-- {body} -->\n",
            "PROCESS_LOG.md": f"| `src/app/retry.py` | `# {body}` |\n",
            "docs/windows.py": f"# {body}\r\nvalue = 1\r\n",
            "docs/last.py": f"# {body}",
        }
        self.assertTrue(workflow.is_attribution_line(f"# {body}".encode()))
        for relative, text in lines.items():
            with self.subTest(relative):
                self.assertFalse(text.isascii())
                self.assertIsNone(workflow.first_non_ascii_line(text.encode("utf-8")))
                path = self.write(relative, text)
                code, out = self.check_output()
                self.assertEqual(code, 0, out)
                path.unlink()

    def test_no_other_line_may_hold_a_character_outside_ascii(self) -> None:
        dash, short_dash, accent = chr(0x2014), chr(0x2013), chr(0xE9)
        source = "https://example.com/docs"
        refused = {
            "a hyphen-like dash of another kind": f"# Adapted from {source} {short_dash} the retry loop",
            "a second long dash": f"# Adapted from {source} {dash} the retry loop {dash} and more",
            "a long dash before the format": f"# note {dash} Adapted from {source} {dash} the retry loop",
            "a rationale that is not ASCII": f"# Adapted from {source} {dash} the caf{accent} loop",
            "a marker that is not ASCII": f"{accent} Adapted from {source} {dash} the retry loop",
            "no rationale": f"# Adapted from {source} {dash} ",
            "no source address": f"# Adapted from the documentation {dash} the retry loop",
            "another scheme": f"# Adapted from ftp://example.com/docs {dash} the retry loop",
            "no space before the dash": f"# Adapted from {source}{dash} the retry loop",
            "no space after the dash": f"# Adapted from {source} {dash}the retry loop",
            "the dash without the format": f"# The loop {dash} adapted from {source}",
            "a word that only ends like the format": f"# ReAdapted from {source} {dash} the retry loop",
            "another letter case": f"# adapted from {source} {dash} the retry loop",
            "a tab inside the rationale": f"# Adapted from {source} {dash} the\tretry loop",
        }
        for label, line in refused.items():
            with self.subTest(label):
                self.assertFalse(workflow.is_attribution_line(line.encode("utf-8")))
                path = self.write("src/app/retry.py", f"first = 1\n{line}\n")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn("src/app/retry.py: non-ASCII byte on line 2", out)
                path.unlink()
        self.assertFalse(workflow.is_attribution_line(b"# Adapted from https://example.com/docs \xe2\x80 the loop"))
        self.assertFalse(workflow.is_attribution_line(b"# Adapted from https://example.com/docs \xff the loop"))

    def test_the_process_log_may_hold_template_attribution_entries(self) -> None:
        dash = chr(0x2014)
        entries = [
            f"src/router.py {dash} hybrid routing scaffold generated by Claude Opus 4.8, refactored for rate limits",
            f"- `src/desk/planner/` {dash} plan scaffold generated by Claude Opus 5.5, predicates rewritten",
            f"* src/gate/ {dash} approval form drafted by Claude Opus 5.5, transaction code changed",
            f"2. evals/harness.py {dash} harness skeleton generated by Claude Opus 5.5, meters added",
        ]
        text = "# Process log\n\n## 3. AI-generated code attribution\n\n" + "\n".join(entries) + "\n"
        for line in entries:
            with self.subTest(line):
                self.assertTrue(workflow.is_attribution_line(line.encode("utf-8"), process_log=True))
                self.assertFalse(workflow.is_attribution_line(line.encode("utf-8")))
        self.write("PROCESS_LOG.md", text)
        code, out = self.check_output()
        self.assertEqual(code, 0, out)

    def test_template_attribution_entries_are_refused_outside_the_process_log_and_when_malformed(self) -> None:
        dash, short_dash = chr(0x2014), chr(0x2013)
        entry = f"src/router.py {dash} hybrid routing scaffold generated by Claude Opus 4.8"
        # Only the deliverable at the root of the assignment is the process log, not a copy elsewhere.
        for relative in ("docs/notes.md", "src/app/PROCESS_LOG.md", "planning/evidence/PROCESS_LOG.md"):
            with self.subTest(relative):
                path = self.write(relative, f"first\n{entry}\n")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"{relative}: non-ASCII byte on line 2", out)
                path.unlink()
        refused = {
            "prose before the dash": f"The router {dash} generated by Claude",
            "a word with no slash or dot": f"Notes {dash} generated by Claude",
            "two long dashes": f"src/router.py {dash} scaffold {dash} refactored",
            "another dash": f"src/router.py {short_dash} hybrid routing scaffold",
            "no description": f"src/router.py {dash} ",
            "a description that is not ASCII": f"src/router.py {dash} caf" + chr(0xE9),
        }
        for label, line in refused.items():
            with self.subTest(label):
                self.assertFalse(workflow.is_attribution_line(line.encode("utf-8"), process_log=True))
                path = self.write("PROCESS_LOG.md", f"# Log\n{line}\n")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn("PROCESS_LOG.md: non-ASCII byte on line 2", out)
                path.unlink()

    def test_the_line_after_an_attribution_line_is_still_judged(self) -> None:
        dash = chr(0x2014)
        text = f"# Adapted from https://example.com/docs {dash} the retry loop\nvalue = 1\nlabel = 'a {dash} b'\n"
        self.write("src/app/retry.py", text)
        self.assertEqual(workflow.first_non_ascii_line(text.encode("utf-8")), 3)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("src/app/retry.py: non-ASCII byte on line 3", out)
        self.assertNotIn("line 1", out)

    def test_a_path_that_is_not_ascii_is_reported_in_ascii(self) -> None:
        names = {"text": "caf" + chr(0xE9) + ".md", "binary": "shot" + chr(0x202F) + "PM.png"}
        for label, name in names.items():
            with self.subTest(label):
                try:
                    path = self.write(f"docs/{name}", "plain text\n")
                except (OSError, UnicodeError):
                    self.skipTest("this file system does not store the name")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn("FAIL  ascii\n      'docs/", out)
                self.assertIn(": the path is not ASCII", out)
                self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)
                self.assertTrue(out.isascii())
                path.unlink()

    def test_binary_deliverables_are_exempt_from_the_text_rules(self) -> None:
        (self.root / "slides.pdf").write_bytes(bytes([0x25, 0x50, 0x44, 0x46, 0xFF, 0xFE]))
        self.assertEqual(self.check_output()[0], 0)

    def test_every_credential_shape_is_reported_by_name_only(self) -> None:
        samples = credential_samples()
        self.assertEqual(set(samples), {name for name, _pattern in workflow.SECRET_PATTERNS})
        for name, sample in samples.items():
            with self.subTest(name):
                path = self.write("config/settings.txt", f"first\nvalue = {sample}\n")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"config/settings.txt: line 2 matches the pattern: {name}", out)
                self.assertNotIn(sample, out)
                path.unlink()

    def test_ordinary_text_is_not_mistaken_for_a_credential(self) -> None:
        harmless = [
            "sha256: " + "0" * 64,
            "see https://example.com:8443/path?x=1 and http://localhost:8080/health",
            "git@example.com:owner/project.git",
            "ask-me-anything is a task-name, not a key",
            "model id 12345:latest",
        ]
        self.write("docs/harmless.md", "\n".join(harmless) + "\n")
        code, out = self.check_output()
        self.assertEqual(code, 0, out)

    def test_a_url_template_or_a_masked_url_is_not_a_credential(self) -> None:
        for line in template_urls():
            with self.subTest(line):
                self.assertEqual(workflow.secret_rule_names(f'DATABASE_URL = f"{line}"'), [])
        self.write("compose.yaml", "".join(f"- {line}\n" for line in template_urls()))
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        code, _out, err = run_cli(self.root, "record", "--kind", "note", "--summary", template_urls()[0])
        self.assertEqual(code, 0, err)

    def test_a_url_with_a_literal_password_is_a_credential(self) -> None:
        for line in literal_credential_urls():
            with self.subTest(line):
                self.assertEqual(workflow.secret_rule_names(f"see {line} for it"), ["url with embedded credentials"])
        self.write("compose.yaml", "".join(f"- {line}\n" for line in literal_credential_urls()))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        for number in range(1, len(literal_credential_urls()) + 1):
            self.assertIn(f"compose.yaml: line {number} matches the pattern: url with embedded credentials", out)

    def test_the_suffix_of_a_name_is_read_the_same_way_on_every_interpreter(self) -> None:
        cases = {
            "a.png": ".png",
            "..png": ".png",
            ".png": "",
            "a.": "",
            "a.b.PDF": ".PDF",
            "docs/..woff2": ".woff2",
            "..": "",
        }
        for name, suffix in cases.items():
            with self.subTest(name):
                self.assertEqual(workflow.name_suffix(name), suffix)
        self.assertTrue(workflow.is_binary("assets/..png"))
        self.assertFalse(workflow.is_binary("assets/.png"))

    def test_forbidden_file_names_are_reported_with_their_reason(self) -> None:
        names = {
            ".env": "environment file",
            ".env.local": "environment file",
            "server.pem": "private key file",
            "bundle.p12": "private key file",
            "bundle.pfx": "private key file",
            "deploy.key": "private key file",
            "id_rsa": "ssh private key",
            "id_ed25519": "ssh private key",
            "auth.json": "oauth or sign-in state",
            "token.json": "oauth or sign-in state",
            "credentials.json": "oauth or sign-in state",
            "client_secret_1.json": "oauth client file",
            "service-account.json": "service account file",
            "service_account_key.json": "service account file",
            # A copy made outside Git keeps any letter case, and direnv files export values too.
            ".ENV": "environment file",
            ".envrc": "environment file",
            ".envrc.local": "environment file",
            "SERVER.PEM": "private key file",
            "Deploy.KEY": "private key file",
            "ID_RSA": "ssh private key",
            "Credentials.json": "oauth or sign-in state",
            "Client_Secret_1.json": "oauth client file",
            "Service-Account.json": "service account file",
            # Only the placeholder spelled exactly .env.example is exempt.
            ".env.Example": "environment file",
            ".env.EXAMPLE": "environment file",
            ".ENV.example": "environment file",
            ".envrc.example": "environment file",
            ".env.example.local": "environment file",
            # A scanner ignore file would silence the push gate's scans, in any letter case.
            ".gitleaksignore": "scanner ignore file",
            ".GitleaksIgnore": "scanner ignore file",
        }
        self.assertEqual(set(names.values()), {label for label, _pattern in workflow.FORBIDDEN_NAMES})
        for name, label in names.items():
            with self.subTest(name):
                path = self.write(f"deploy/{name}", "{}\n")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(
                    f"FAIL  forbidden-files\n      deploy/{name}: {label} must not be tracked or shipped", out
                )
                self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)
                path.unlink()
        self.write("deploy/.env.example", "API_VALUE=\n")
        self.assertEqual(self.check_output()[0], 0)

    def test_code_must_not_reach_into_earlier_assignments(self) -> None:
        earlier_path = "assignment" + str(3) + "/src"
        earlier_module = "from a" + str(3) + "_router import route"
        for label, line in {"path": f'SOURCE = "{earlier_path}"', "module": earlier_module}.items():
            with self.subTest(label):
                path = self.write("src/app/module.py", line + "\n")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn("FAIL  independence", out)
                path.unlink()
        self.write("docs/history.md", f"Lessons were taken from {earlier_path}.\n")
        self.write("planning/evidence/audit.json", json.dumps({"compared_with": earlier_path}) + "\n")
        self.assertEqual(self.check_output()[0], 0)

    def test_invalid_json_is_reported_without_echoing_content(self) -> None:
        self.write("planning/evidence/broken.json", '{"value": UNQUOTED-CONTENT}\n')
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/evidence/broken.json: not valid JSON", out)
        self.assertNotIn("UNQUOTED-CONTENT", out)

    def test_json_that_conforming_readers_refuse_or_read_differently_is_reported(self) -> None:
        cases = {
            "NaN and Infinity are not JSON numbers": ['{"p95": NaN}', '{"cost": Infinity}', "[-Infinity]"],
            "an object repeats a key": ['{"x": 1, "x": 2}', '{"outer": {"y": true, "y": false}}'],
            # Python reads these as infinity; other readers keep the number or refuse the document.
            "a number overflows to infinity": ['{"p95": 1e400}', "[-1e400]", '{"x": 1E309}', "[" + "9" * 400 + "]"],
            # Other readers refuse half of a surrogate pair or replace it.
            "a string or a key holds an unpaired surrogate": [
                '{"name": "\\ud800"}',
                '{"\\udc00": 1}',
                '{"list": ["a\\ud83d"]}',
                '"\\udfff"',
            ],
        }
        for message, documents in cases.items():
            for document in documents:
                with self.subTest(document):
                    path = self.write("planning/evidence/metrics.json", document + "\n")
                    code, out = self.check_output()
                    self.assertEqual(code, 1)
                    self.assertIn(f"planning/evidence/metrics.json: not valid JSON: {message}\n", out)
                    path.unlink()
        self.write("planning/evidence/metrics.json", '{"p95": 1.5e3, "values": [1, 2], "note": "NaN"}\n')
        self.assertEqual(self.check_output()[0], 0)
        finite = (
            '{"max": 1.7976931348623157e308, "tiny": 1e-400, "pair": "\\ud83d\\ude00", "big": 12345678901234567890}'
        )
        self.write("planning/evidence/metrics.json", finite + "\n")
        self.assertEqual(self.check_output()[0], 0)

    def test_a_long_run_of_dotted_text_is_scanned_without_quadratic_time(self) -> None:
        # With an unbounded scheme the url pattern took time that grows with the square of the run's
        # length (about 14 seconds for the second line); the scheme now has at most 32 characters, and
        # without "://" in the line the pattern is not run at all.
        for label, line in {
            "no scheme separator": "a." * 120_000,
            "a separator after it": "a." * 120_000 + "://",
        }.items():
            with self.subTest(label):
                started = time.monotonic()
                self.assertEqual(workflow.secret_rule_names(line), [])
                self.assertLess(time.monotonic() - started, 2.0)
        patterns = dict(workflow.SECRET_PATTERNS)
        for name, marker in workflow.PATTERN_MARKERS.items():
            with self.subTest(name):
                self.assertIn(marker, patterns[name].pattern, "a marker must be text that every match holds")

    def test_the_url_pattern_reads_an_empty_user_name_and_a_percent_sign_as_written(self) -> None:
        url = "url with embedded credentials"
        empty_user = "".join(["redis", ":", "//", ":", "hunter2", "@", "cache:6379"])
        encoded = "".join(["postgresql", ":", "//", "desk", ":", "%21s3cr3t", "@", "db"])
        placeholders = ["".join(["mysql", ":", "//", "app", ":", value, "@", "db"]) for value in ("%s", "%(pw)s")]
        self.assertEqual(workflow.secret_rule_names(empty_user), [url])
        self.assertEqual(workflow.secret_rule_names(encoded), [url])
        for line in placeholders:
            with self.subTest(line):
                self.assertEqual(workflow.secret_rule_names(line), [])
        # A scheme longer than 32 characters still matches from a later word boundary.
        long_scheme = "".join(["x-" * 20, "db", ":", "//", "desk", ":", "hunter2", "@", "db"])
        self.assertEqual(workflow.secret_rule_names(long_scheme), [url])

    def test_every_symbolic_link_is_reported_in_a_plain_copy(self) -> None:
        links = self.three_links()
        code, out = self.check_output()
        self.assertEqual(code, 1)
        for relative in links:
            self.assertIn(f"{relative}: symbolic links are not allowed", out)
        self.assertNotIn("cannot be read", out)
        self.assertIn(f"{len(workflow.RULES) - 1} of {len(workflow.RULES)} rules passed", out)

    def test_the_content_rules_do_not_read_through_a_link(self) -> None:
        # The target would fail every content rule: it is not JSON, not ASCII, holds a
        # credential-shaped value and names a path into an earlier assignment.
        outside = self.base / "outside.json"
        earlier_path = "assignment" + str(3) + "/src"
        lines = ["value = " + credential_samples()["tavily api key"], "dash " + chr(0x2014), earlier_path]
        outside.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.link("config/settings.json", str(outside))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  forbidden-files\n      config/settings.json: symbolic links are not allowed", out)
        for rule in ("ascii", "secrets", "independence", "json"):
            self.assertIn(f"PASS  {rule}\n", out)

    def test_the_tool_source_passes_its_own_text_rules(self) -> None:
        source = (ASSIGNMENT_ROOT / "scripts" / "workflow.py").read_text(encoding="ascii")
        self.write("scripts/workflow.py", source)
        self.write("tests/test_workflow.py", Path(__file__).read_text(encoding="ascii"))
        code, out = self.check_output()
        self.assertEqual(code, 0, out)


class EvidenceRefusalTests(TreeCase):
    """Evidence is pinned for good: a file the check would fail is refused before an event pins it,
    and the check applies the rules on where evidence lies to every event, however it was written."""

    PROMPT = (
        "# Start\n\n"
        "- Captured at (UTC): 2026-11-19T07:00:00Z\n- Source: owner\n- Capture mode: translation\n- Milestone: M0\n\n"
        "## Translated request\n\ntext\n\n## Agent interpretation\n\ntext\n"
    )

    def refused(self, *arguments: str) -> str:
        """Run a command that must be refused without writing an event; return its error output."""
        before = event_files(self.root)
        code, out, err = run_cli(self.root, *arguments)
        self.assertEqual(code, 2, out + err)
        self.assertEqual(event_files(self.root), before)
        return err

    def test_evidence_that_would_fail_a_content_rule_is_refused_before_it_is_pinned(self) -> None:
        dash, quote = chr(0x2014), chr(0x2019)
        sample = credential_samples()["tavily api key"]
        self.write("planning/README.md", "# Planning\n\ndecisions/0001-example.md decisions/0002-b.md\n")
        self.write("planning/decisions/0001-example.md", decision_text("0001", "accepted"))
        cases: dict[str, tuple[str, str]] = {
            "planning/evidence/review.md": (f"it{quote}s done\n", "ascii: non-ASCII byte on line 1"),
            "planning/evidence/PROCESS_LOG.md": (
                f"# Log\nsrc/router.py {dash} scaffold by a model\n",
                "ascii: non-ASCII byte on line 2",
            ),
            "planning/evidence/run.json": ('{"passed": true,}\n', "json: not valid JSON: JSONDecodeError"),
            "planning/evidence/metrics.json": (
                '{"p95": NaN}\n',
                "json: not valid JSON: NaN and Infinity are not JSON numbers",
            ),
            "planning/evidence/probe.py.txt": (
                f"value = {sample}\n",
                "secrets: line 1 matches the pattern: tavily api key",
            ),
            "planning/evidence/both.json": (
                '{"note": "a' + dash + 'b",}\n',
                "ascii: non-ASCII byte on line 1; json: not valid JSON: JSONDecodeError",
            ),
            "planning/decisions/0001-other.md": (
                decision_text("0001", "accepted"),
                "records: decision number 0001 is also used by 0001-example.md",
            ),
            # The check names only the record that sorts later; the refusal must not depend on the order.
            "planning/decisions/0001-aaa.md": (
                decision_text("0001", "accepted"),
                "records: decision number 0001 is also used by 0001-example.md",
            ),
            "planning/decisions/0002-b.md": (
                decision_text("0002", "accepted").replace(
                    "- Captured at (UTC): 2026-11-19T07:00:00Z", "- Captured at (UTC): 2026-11-19 07:00 UTC"
                ),
                f"records: {workflow.CAPTURED_AT_MESSAGE}",
            ),
            "planning/decisions/0003-c.md": (
                decision_text("0003", "proposed", "- Supersedes: ADR 0001"),
                f"records: {workflow.LINK_EFFECT_MESSAGE}",
            ),
            "planning/decisions/0004-d.md": (
                decision_text("0004").replace("## Alternatives", "## Options"),
                "records: missing: ## Alternatives",
            ),
            "planning/decisions/Draft.md": (
                decision_text("0005"),
                "records: decision files are named NNNN-kebab-case.md",
            ),
            "planning/prompts/2026-11-19T070001Z-start.md": (
                self.PROMPT,
                "records: the file name does not carry the Captured at (UTC) time",
            ),
        }
        owners = {"planning/decisions": "decision", "planning/prompts": "prompt"}
        for relative, (text, problem) in cases.items():
            with self.subTest(relative):
                path = self.write(relative, text)
                kind = owners.get(relative.rsplit("/", 1)[0], "note")
                err = self.refused("record", "--kind", kind, "--summary", "Pin it", "--evidence", relative)
                self.assertEqual(err, f"error: evidence would fail the check ({problem}); fix it first: {relative}\n")
                self.assertNotIn(sample, err)
                path.unlink()

    def test_milestone_evidence_is_refused_the_same_way(self) -> None:
        self.write("planning/evidence/review.md", "it" + chr(0x2019) + "s done\n")
        err = self.refused(
            "milestone",
            "--id",
            "M0",
            "--status",
            "in_progress",
            "--summary",
            "Started",
            "--evidence",
            "planning/evidence/review.md",
        )
        self.assertIn("error: evidence would fail the check (ascii: non-ASCII byte on line 1)", err)

    def test_a_record_is_pinned_only_by_an_event_of_its_own_kind(self) -> None:
        # A completion that pinned a record could not release it while it holds its milestone: refuse before pinning.
        decision, prompt = "planning/decisions/0001-example.md", "planning/prompts/2026-11-19T070000Z-start.md"
        self.write("planning/README.md", "# Planning\n\ndecisions/0001-example.md\n")
        self.write(decision, decision_text("0001", "accepted"))
        self.write(prompt, self.PROMPT)
        report = {"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": "M0", "checks": []}
        self.write("planning/evidence/acceptance.json", json.dumps(report) + "\n")
        cases = {
            decision: ("decision", ("note", "change", "prompt")),
            prompt: ("prompt", ("note", "change", "decision")),
        }
        for record, (owner, others) in cases.items():
            for kind in others:
                with self.subTest(record=record, kind=kind):
                    err = self.refused("record", "--kind", kind, "--summary", "Pin it", "--evidence", record)
                    expected = f"a {owner} record is pinned only by a {owner} event, not by a {kind} event"
                    self.assertEqual(err, f"error: {expected}: {record}\n")
            for status in ("in_progress", "complete"):
                with self.subTest(record=record, status=status):
                    command = ["milestone", "--id", "M0", "--status", status, "--summary", "Pin it"]
                    err = self.refused(
                        *command, "--evidence", "planning/evidence/acceptance.json", "--evidence", record
                    )
                    expected = f"a {owner} record is pinned only by a {owner} event, not by a milestone event"
                    self.assertEqual(err, f"error: {expected}: {record}\n")
        self.record("Decision", decision, kind="decision")
        self.record("Prompt", prompt, kind="prompt")
        self.assertEqual(self.check_output()[0], 0)

    def test_an_acceptance_report_is_refused_by_any_event_while_a_citation_fails(self) -> None:
        run = self.write("planning/evidence/run.json", "{}\n")
        nan = self.write("planning/evidence/nan.json", '{"p95": NaN}\n')
        report = "planning/evidence/acceptance-draft.json"
        outside = "cites evidence that is not a file under planning/evidence/ other than the report"
        cases: dict[str, dict[str, object]] = {
            "cites evidence that changed after it was recorded: planning/evidence/run.json": {
                **digest_entry(run, self.root),
                "sha256": ZERO_DIGEST,
            },
            "cites evidence that is missing: planning/evidence/none.json": {
                "path": "planning/evidence/none.json",
                "sha256": ZERO_DIGEST,
            },
            f"{outside}: README.md": digest_entry(self.root / "README.md", self.root),
            "cites evidence that would fail the check (json: not valid JSON: NaN and Infinity are not JSON numbers): "
            "planning/evidence/nan.json": digest_entry(nan, self.root),
        }
        commands = {
            "note": ("record", "--kind", "note", "--summary", "Draft"),
            "milestone in progress": ("milestone", "--id", "M0", "--status", "in_progress", "--summary", "Draft"),
        }

        def draft(cited: dict[str, object]) -> None:
            checks = [{"id": "T-OBJ-01", "status": "pass", "evidence": [cited]}]
            document = {"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": "M0", "checks": checks}
            self.write(report, json.dumps(document) + "\n")

        for problem, cited in cases.items():
            draft(cited)
            for label, command in commands.items():
                with self.subTest(problem=problem, command=label):
                    err = self.refused(*command, "--evidence", report)
                    expected = f"evidence is an acceptance report whose citations would fail (check T-OBJ-01 {problem})"
                    self.assertEqual(err, f"error: {expected}; fix it first: {report}\n")
        nan.unlink()
        draft(digest_entry(run, self.root))
        self.record("Draft", report)
        self.assertEqual(self.check_output()[0], 0)

    def test_a_record_not_yet_in_the_decision_index_and_an_attribution_line_can_be_pinned(self) -> None:
        # The index is fixed in planning/README.md, which is never pinned; the pinned record is untouched.
        self.write("planning/decisions/0001-example.md", decision_text("0001", "accepted"))
        self.record("Decision", "planning/decisions/0001-example.md", kind="decision")
        self.assertIn(workflow.NOT_INDEXED, self.check_output()[1])
        attribution = "# Adapted from https://example.com/docs " + chr(0x2014) + " the loop follows it\n"
        self.record("Attributed probe", str(self.write("planning/evidence/probe.py.txt", attribution)))
        self.write("planning/README.md", "# Planning\n\ndecisions/0001-example.md\n")
        self.assertEqual(self.check_output()[0], 0)

    def test_evidence_spelled_otherwise_than_its_directory_lists_it_is_refused(self) -> None:
        self.write("planning/evidence/Report.json", "{}\n")
        with listed_in_lower_case("evidence"):
            err = self.refused(
                "record", "--kind", "note", "--summary", "x", "--evidence", "planning/evidence/Report.json"
            )
        expected = "error: evidence path is not spelled as the directory lists it: planning/evidence/Report.json\n"
        self.assertEqual(err, expected)

    def test_the_check_applies_the_rules_on_where_evidence_lies_to_every_event(self) -> None:
        first = self.record("First")
        self.write("planning/TEST_PLAN.md", "# Plan\n")
        self.write("planning/evidence/build/run.json", "{}\n")
        self.write("planning/evidence/credentials.json", "{}\n")
        roots = workflow.OUTSIDE_EVIDENCE_ROOTS
        cases = {
            "README.md": roots,
            "planning/STATUS.md": roots,
            "planning/TEST_PLAN.md": roots,
            f"planning/events/{first.name}": "an event cannot be evidence for another event",
            "planning/evidence/build/run.json": UNDER_BUILD,
            "planning/evidence/credentials.json": "evidence has a forbidden file name (oauth or sign-in state)",
        }
        for relative, refusal in cases.items():
            with self.subTest(relative):
                forged = forge_event(self.root, evidence=[digest_entry(self.root / relative, self.root)])
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"FAIL  evidence\n      planning/events/{forged.name}: {refusal}: {relative}\n", out)
                forged.unlink()

    def test_the_check_refuses_pinned_evidence_spelled_otherwise_or_behind_a_link(self) -> None:
        self.write("planning/evidence/Probe.json", "{}\n")
        forged = forge_event(self.root, evidence=[digest_entry(self.root / "planning/evidence/Probe.json", self.root)])
        with listed_in_lower_case("evidence"):
            code, out = self.check_output()
        self.assertEqual(code, 1)
        refusal = "evidence path is not spelled as the directory lists it"
        self.assertIn(f"planning/events/{forged.name}: {refusal}: planning/evidence/Probe.json\n", out)
        forged.unlink()
        link = self.link("planning/evidence/link.json", "../../README.md")
        forged = forge_event(
            self.root, evidence=[{"path": "planning/evidence/link.json", "sha256": workflow.sha256_file(link)}]
        )
        code, out = self.check_output()
        self.assertEqual(code, 1)
        refusal = "evidence is a symbolic link or lies under one"
        self.assertIn(f"planning/events/{forged.name}: {refusal}: planning/evidence/link.json\n", out)


class WithdrawalTests(TreeCase):
    """A withdrawal event releases one pin of an earlier event for a stated reason; every other pin still holds."""

    RECORD = "planning/decisions/0001-example.md"
    REASON = "Pinned without its Technical risk line; corrected and recorded again"

    def setUp(self) -> None:
        super().setUp()
        self.write("planning/README.md", "# Planning\n\n[0001](decisions/0001-example.md)\n")

    def pin(self, kind: str, *paths: str, content_rules: bool = True) -> Path:
        """Record an event of this kind that pins the files; without content rules, as the tool once did."""
        before = set(event_files(self.root))
        arguments = [item for path in paths for item in ("--evidence", path)]
        with contextlib.ExitStack() as stack:
            if not content_rules:
                stack.enter_context(mock.patch.object(workflow, "content_problems", return_value=[]))
            code, _out, err = run_cli(self.root, "record", "--kind", kind, "--summary", f"A {kind}", *arguments)
        self.assertEqual(code, 0, err)
        (created,) = set(event_files(self.root)) - before
        return created

    def withdraw(self, identifier: str, path: str, summary: str = REASON) -> tuple[int, str, str]:
        arguments = ["--kind", "withdrawal", "--withdraws", identifier, "--path", path, "--summary", summary]
        return run_cli(self.root, "record", *arguments)

    def withdrawn(self, identifier: str, path: str) -> Path:
        """Withdraw a pin through the command line and return the new withdrawal event."""
        before = set(event_files(self.root))
        code, out, err = self.withdraw(identifier, path)
        self.assertEqual(code, 0, err)
        (created,) = set(event_files(self.root)) - before
        self.assertIn(f"recorded planning/events/{created.name}", out)
        return created

    def refused(self, *arguments: str) -> str:
        """Run a record command that must be refused without writing an event; return its error output."""
        before = event_files(self.root)
        code, out, err = run_cli(self.root, "record", *arguments)
        self.assertEqual((code, out), (2, ""), err)
        self.assertEqual(event_files(self.root), before)
        return err

    def complete_m0(self, report: str = MilestoneTests.REPORT, cited: str = MilestoneTests.RUN) -> Path:
        """Complete M0 with an acceptance report that cites one file, written as {} when missing; return the event."""
        self.write("planning/REQUIREMENTS.md", MilestoneTests.REGISTER)
        self.write("planning/TEST_PLAN.md", MilestoneTests.PLAN)
        if not (self.root / cited).exists():
            self.write(cited, "{}\n")
        entry = digest_entry(self.root / cited, self.root)
        checks = [{"id": item, "status": "pass", "evidence": [entry]} for item in ("T-OBJ-01", "T-OBJ-02")]
        document = {"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": "M0", "checks": checks}
        self.write(report, json.dumps(document) + "\n")
        return self.milestone_event("complete", report)

    def milestone_event(self, status: str, *evidence: str) -> Path:
        """Record an event of M0 with this status, regenerate the status page and return the event."""
        before = set(event_files(self.root))
        arguments = ["--id", "M0", "--status", status, "--summary", f"M0 {status}"]
        arguments += [item for path in evidence for item in ("--evidence", path)]
        code, _out, err = run_cli(self.root, "milestone", *arguments)
        self.assertEqual(code, 0, err)
        run_cli(self.root, "status")
        (created,) = set(event_files(self.root)) - before
        return created

    def withdraw_citation(self, report: str, path: str, summary: str = REASON) -> tuple[int, str, str]:
        arguments = ["--kind", "withdrawal", "--cited-by", report, "--path", path, "--summary", summary]
        return run_cli(self.root, "record", *arguments)

    def citation_withdrawn(self, report: str, path: str) -> Path:
        """Withdraw one citation of a report through the command line and return the new withdrawal event."""
        before = set(event_files(self.root))
        code, out, err = self.withdraw_citation(report, path)
        self.assertEqual(code, 0, err)
        (created,) = set(event_files(self.root)) - before
        self.assertIn(f"recorded planning/events/{created.name}", out)
        return created

    def test_a_pin_is_withdrawn_and_the_corrected_file_is_recorded_again(self) -> None:
        self.write(self.RECORD, decision_text("0001", "accepted").replace("- Technical risk: low.\n", ""))
        first = self.pin("decision", self.RECORD, content_rules=False)
        pinned = load_event(first)["evidence"][0]["sha256"]
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  records\n      {self.RECORD}: missing: Technical risk\n", out)
        # Corrected without a withdrawal, the record no longer matches its pin: a dead end.
        self.write(self.RECORD, decision_text("0001", "accepted"))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(
            f"planning/events/{first.name}: referenced file changed after it was recorded: {self.RECORD}", out
        )
        self.assertIn("PASS  records\n", out)
        withdrawal = self.withdrawn(first.stem, self.RECORD)
        event = load_event(withdrawal)
        self.assertEqual(event["kind"], "withdrawal")
        self.assertEqual(event["summary"], self.REASON)
        self.assertEqual(event["withdraws"], {"event": first.stem, "path": self.RECORD, "sha256": pinned})
        self.assertEqual(event["evidence"], [])
        self.assertEqual(event["previous"], [first.stem])
        self.assertEqual(f"{event['id']}.json", withdrawal.name)
        self.assertEqual(event["seal"], workflow.compute_seal(event))
        self.assertEqual(workflow.withdrawn_pins(self.root), {(first.stem, self.RECORD, pinned)})
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        again = self.pin("decision", self.RECORD)
        self.assertEqual(load_event(again)["previous"], [withdrawal.stem])
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        # The earlier event stays, and the new pin holds the corrected file like any other pin.
        self.assertTrue(first.is_file())
        self.write(self.RECORD, decision_text("0001", "accepted") + "\nA later edit.\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(
            f"planning/events/{again.name}: referenced file changed after it was recorded: {self.RECORD}", out
        )
        self.assertNotIn(f"planning/events/{first.name}: referenced file", out)

    def test_a_withdrawn_file_is_still_judged_by_the_content_rules(self) -> None:
        self.write(self.RECORD, decision_text("0001", "accepted").replace("- Technical risk: low.\n", ""))
        first = self.pin("decision", self.RECORD, content_rules=False)
        self.withdrawn(first.stem, self.RECORD)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  records\n      {self.RECORD}: missing: Technical risk\n", out)
        self.assertIn("PASS  evidence\n", out)
        # Its new pin is refused until it is corrected, as every new pin is.
        err = run_cli(self.root, "record", "--kind", "decision", "--summary", "Again", "--evidence", self.RECORD)[2]
        self.assertIn("error: evidence would fail the check (records: missing: Technical risk)", err)

    def test_a_withdrawn_file_that_holds_a_credential_can_be_removed(self) -> None:
        probe = "planning/evidence/probe.py.txt"
        self.write(probe, f"value = {credential_samples()['tavily api key']}\n")
        first = self.pin("change", probe, content_rules=False)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"{probe}: line 1 matches the pattern: tavily api key", out)
        (self.root / probe).unlink()
        self.assertIn(f"referenced file is missing: {probe}", self.check_output()[1])
        self.withdrawn(first.stem, probe)
        code, out = self.check_output()
        self.assertEqual(code, 0, out)

    def test_each_refusal_names_its_reason_and_writes_nothing(self) -> None:
        self.write(self.RECORD, decision_text("0001", "accepted"))
        first = self.pin("decision", self.RECORD)
        self.write("planning/evidence/other.json", "{}\n")
        sample = credential_samples()["nvidia api key"]
        missing = "20261119T070000000000Z-note-0123456789"
        cases: dict[str, tuple[str, str, str]] = {
            f"the ledger holds no event {missing}": (missing, self.RECORD, self.REASON),
            f"the event {first.stem} does not pin planning/evidence/other.json; it pins {self.RECORD}": (
                first.stem,
                "planning/evidence/other.json",
                self.REASON,
            ),
            "--withdraws needs an event id, <stamp>-<kind>-<seal prefix>: latest": ("latest", self.RECORD, self.REASON),
            f"--path needs the path that the event pins, as the event stores it: ../{self.RECORD}": (
                first.stem,
                f"../{self.RECORD}",
                self.REASON,
            ),
            f"--path needs the path that the event pins, as the event stores it: /{self.RECORD}": (
                first.stem,
                f"/{self.RECORD}",
                self.REASON,
            ),
            "the summary is empty": (first.stem, self.RECORD, "   "),
            "the summary is not ASCII": (first.stem, self.RECORD, "caf" + chr(0xE9)),
            f"the summary is longer than {workflow.SUMMARY_LIMIT} characters": (
                first.stem,
                self.RECORD,
                "x" * (workflow.SUMMARY_LIMIT + 1),
            ),
            "the summary looks like a credential (nvidia api key)": (first.stem, self.RECORD, f"value {sample}"),
        }
        for expected, (identifier, path, summary) in cases.items():
            with self.subTest(expected):
                arguments = ["--withdraws", identifier, "--path", path, "--summary", summary]
                err = self.refused("--kind", "withdrawal", *arguments)
                self.assertTrue(err.startswith(f"error: {expected}"), err)
                self.assertNotIn(sample, err)
        withdrawal = self.withdrawn(first.stem, f"./{self.RECORD}")
        self.assertEqual(load_event(withdrawal)["withdraws"]["path"], self.RECORD)
        err = self.refused("--kind", "withdrawal", "--withdraws", first.stem, "--path", self.RECORD, "--summary", "x")
        self.assertEqual(
            err, f"error: the pin of {self.RECORD} in {first.stem} was already withdrawn by {withdrawal.stem}\n"
        )

    def test_the_options_of_a_withdrawal_belong_to_it_alone(self) -> None:
        self.write(self.RECORD, decision_text("0001", "accepted"))
        first = self.pin("decision", self.RECORD)
        complete = ["--kind", "withdrawal", "--withdraws", first.stem, "--path", self.RECORD, "--summary", "x"]
        report = MilestoneTests.REPORT
        cases = {
            "--withdraws, --cited-by and --path belong to --kind withdrawal only": [
                ["--kind", "note", "--withdraws", first.stem, "--summary", "x"],
                ["--kind", "note", "--cited-by", report, "--summary", "x"],
                ["--kind", "decision", "--path", self.RECORD, "--summary", "x", "--evidence", self.RECORD],
            ],
            "--kind withdrawal needs --path <path> and either --withdraws <event id>, for a pin, or --cited-by "
            "<acceptance report>, for a citation": [
                ["--kind", "withdrawal", "--withdraws", first.stem, "--summary", "x"],
                ["--kind", "withdrawal", "--cited-by", report, "--summary", "x"],
                ["--kind", "withdrawal", "--path", self.RECORD, "--summary", "x"],
                [*complete, "--cited-by", report],
            ],
            "a withdrawal pins no evidence; record the corrected file in a new event after it": [
                [*complete, "--evidence", self.RECORD],
            ],
        }
        for expected, commands in cases.items():
            for arguments in commands:
                with self.subTest(arguments):
                    self.assertEqual(self.refused(*arguments), f"error: {expected}\n")
        with self.assertRaises(ValueError):
            workflow.append_event(self.root, "withdrawal", "No pin named")

    def test_a_pin_that_no_new_event_would_follow_is_refused(self) -> None:
        # A damaged event that names itself is named, so it is no tip, and no new event would follow it.
        self.write(self.RECORD, decision_text("0001", "accepted"))
        moment = dt.datetime(2026, 11, 19, 7, 0, tzinfo=dt.UTC)
        looped = f"{moment.strftime(workflow.STAMP_FORMAT)}-note-aaaaaaaaaa"
        entry = digest_entry(self.root / self.RECORD, self.root)
        forge_event(self.root, at=moment, prefix="aaaaaaaaaa", previous=[looped], evidence=[entry])
        self.assertEqual(workflow.ledger_tips(self.root), [])
        arguments = ["--withdraws", looped, "--path", self.RECORD, "--summary", self.REASON]
        err = self.refused("--kind", "withdrawal", *arguments)
        self.assertEqual(err, f"error: the event {looped} is not earlier in the chain than a new event would be\n")

    def latest_completion_refusal(self, completion: Path) -> str:
        return (
            f"the event {completion.stem} completes M0, and no later event of M0 replaces it, so its pins are never "
            "withdrawn: record a later event of M0 first, such as a reopen (milestone --status in_progress), and "
            "withdraw then"
        )

    def test_a_pin_of_a_milestone_completion_is_withdrawn_only_once_a_later_event_replaces_it(self) -> None:
        report = MilestoneTests.REPORT
        completion = self.complete_m0()
        arguments = ["--kind", "withdrawal", "--withdraws", completion.stem, "--path", report, "--summary", "x"]
        self.assertEqual(self.refused(*arguments), f"error: {self.latest_completion_refusal(completion)}\n")
        # A milestone event that does not complete its milestone is an event like the others.
        before = set(event_files(self.root))
        start = ["--id", "M1", "--status", "in_progress", "--summary", "Started", "--evidence", MilestoneTests.RUN]
        self.assertEqual(run_cli(self.root, "milestone", *start)[0], 0)
        (started,) = set(event_files(self.root)) - before
        self.withdrawn(started.stem, MilestoneTests.RUN)
        # A reopen replaces the completion: its pin of the report is released, and the report may change.
        self.milestone_event("in_progress")
        pinned = load_event(completion)["evidence"][0]
        withdrawal = self.withdrawn(completion.stem, report)
        self.assertEqual(load_event(withdrawal)["withdraws"], {"event": completion.stem, **pinned})
        self.write(report, '{"replaced": true}\n')
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        # A newer completion holds the state of M0 again, and none of its pins is withdrawn.
        newer = "planning/evidence/acceptance-2.json"
        again = self.complete_m0(report=newer)
        arguments = ["--kind", "withdrawal", "--withdraws", again.stem, "--path", newer, "--summary", "x"]
        self.assertEqual(self.refused(*arguments), f"error: {self.latest_completion_refusal(again)}\n")

    def test_a_citation_of_a_report_that_only_replaced_completions_pin_is_withdrawn(self) -> None:
        report, run = MilestoneTests.REPORT, MilestoneTests.RUN
        completion = self.complete_m0()
        cited = digest_entry(self.root / run, self.root)
        # The cited file turns out to hold data that must not stay.
        self.write(run, '{"value": "must not stay"}\n')
        changed = f"the acceptance report {report} cites a file that changed after it was recorded: {run}"
        self.assertIn(f"planning/events/{completion.name}: {changed}\n", self.check_output()[1])
        # While the completion holds the state of M0, its report keeps every citation.
        refusal = (
            f"{report} is pinned by {completion.stem}, which completes M0, and no later event of M0 replaces it, so "
            "its citations stay pinned: record a later event of M0 first, such as a reopen (milestone --status "
            "in_progress), and withdraw then"
        )
        arguments = ["--kind", "withdrawal", "--cited-by", report, "--path", run, "--summary", self.REASON]
        self.assertEqual(self.refused(*arguments), f"error: {refusal}\n")
        self.milestone_event("in_progress")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  evidence\n      planning/events/{completion.name}: {changed}\n", out)
        self.assertIn("PASS  milestones\n", out)
        withdrawal = self.citation_withdrawn(report, run)
        event = load_event(withdrawal)
        self.assertEqual(event["withdraws"], {"report": report, "path": run, "sha256": cited["sha256"]})
        self.assertEqual(event["evidence"], [])
        self.assertEqual(event["seal"], workflow.compute_seal(event))
        self.assertEqual(self.check_output()[0], 0)
        (self.root / run).unlink()
        self.assertEqual(self.check_output()[0], 0)
        # The report itself is still pinned by the completion until that pin is withdrawn as well.
        original = (self.root / report).read_bytes()
        (self.root / report).write_bytes(original + b"\n")
        self.assertIn(f"referenced file changed after it was recorded: {report}", self.check_output()[1])
        (self.root / report).write_bytes(original)
        self.withdrawn(completion.stem, report)
        (self.root / report).unlink()
        self.assertEqual(self.check_output()[0], 0)

    def test_the_documented_remedy_for_a_file_that_a_completion_cites_now_ends_the_dead_end(self) -> None:
        old, report = "planning/evidence/design-gate.json", MilestoneTests.REPORT
        self.write(old, '{"gate": "first"}\n')
        note = self.pin("note", old)
        first = self.complete_m0(cited=old)
        # The remedy: reopen M0, record a corrected file and complete M0 again with a new report.
        self.milestone_event("in_progress")
        corrected = "planning/evidence/design-gate-2.json"
        self.write(corrected, '{"gate": "second"}\n')
        self.pin("note", corrected)
        newer = "planning/evidence/acceptance-2.json"
        second = self.complete_m0(report=newer, cited=corrected)
        self.withdrawn(note.stem, old)
        (self.root / old).unlink()
        code, out = self.check_output()
        self.assertEqual(code, 1)
        missing = f"the acceptance report {report} cites a file that is missing: {old}"
        self.assertIn(f"FAIL  evidence\n      planning/events/{first.name}: {missing}\n", out)
        # The replaced completion lets its report and that report's citations go; the newer one holds its own.
        self.citation_withdrawn(report, old)
        self.assertEqual(self.check_output()[0], 0)
        self.withdrawn(first.stem, report)
        (self.root / report).unlink()
        self.assertEqual(self.check_output()[0], 0)
        arguments = ["--kind", "withdrawal", "--withdraws", second.stem, "--path", newer, "--summary", "x"]
        self.assertEqual(self.refused(*arguments), f"error: {self.latest_completion_refusal(second)}\n")
        err = self.refused("--kind", "withdrawal", "--cited-by", newer, "--path", corrected, "--summary", "x")
        self.assertTrue(err.startswith(f"error: {newer} is pinned by {second.stem}, which completes M0"), err)

    def test_each_refusal_of_a_citation_withdrawal_names_its_reason(self) -> None:
        report, run = MilestoneTests.REPORT, MilestoneTests.RUN
        completion = self.complete_m0()
        draft = {"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": "M0", "checks": []}
        self.write("planning/evidence/draft.json", json.dumps(draft) + "\n")
        self.write("planning/evidence/other.json", "{}\n")
        cases: dict[str, tuple[str, str]] = {
            f"{run} is not an acceptance report: a JSON file under planning/evidence/ with schema "
            f"{workflow.ACCEPTANCE_SCHEMA}": (run, run),
            "no event pins planning/evidence/draft.json, so no citation is pinned through it": (
                "planning/evidence/draft.json",
                run,
            ),
            f"--cited-by needs the path of the acceptance report, as the events store it: ../{report}": (
                f"../{report}",
                run,
            ),
            f"--path needs a relative path inside the assignment that the report cites: /{run}": (report, f"/{run}"),
            f"{report} is pinned by {completion.stem}, which completes M0": (report, run),
        }
        for expected, (cited_by, path) in cases.items():
            with self.subTest(expected):
                err = self.refused("--kind", "withdrawal", "--cited-by", cited_by, "--path", path, "--summary", "x")
                self.assertTrue(err.startswith(f"error: {expected}"), err)
        # Another event pins the report too: its pin holds the citations until it is withdrawn.
        also = self.pin("change", report)
        self.milestone_event("in_progress")
        err = self.refused("--kind", "withdrawal", "--cited-by", report, "--path", run, "--summary", "x")
        expected = (
            f"error: {report} is also pinned by {also.stem}, which is not a milestone completion, so its citations "
            f"stay pinned: withdraw that pin first (--withdraws {also.stem} --path {report})\n"
        )
        self.assertEqual(err, expected)
        err = self.refused(
            "--kind", "withdrawal", "--cited-by", report, "--path", "planning/evidence/other.json", "--summary", "x"
        )
        self.assertEqual(
            err, f"error: {report} does not cite planning/evidence/other.json in a passed check; it cites {run}\n"
        )
        self.withdrawn(also.stem, report)
        withdrawal = self.citation_withdrawn(report, run)
        err = self.refused("--kind", "withdrawal", "--cited-by", report, "--path", run, "--summary", "x")
        self.assertEqual(err, f"error: the citation of {run} in {report} was already withdrawn by {withdrawal.stem}\n")
        original = (self.root / report).read_bytes()
        (self.root / report).write_bytes(original + b"\n")
        err = self.refused("--kind", "withdrawal", "--cited-by", report, "--path", run, "--summary", "x")
        expected = f"error: {report} matches no digest that an event pinned for it, so no citation is pinned\n"
        self.assertEqual(err, expected)
        (self.root / report).write_bytes(original)

    def complete_m0_citing(self, *spellings: str) -> Path:
        """Complete M0 with a report whose two checks cite RUN, written as {}, in these spellings; return the event."""
        report, run = MilestoneTests.REPORT, MilestoneTests.RUN
        self.write("planning/REQUIREMENTS.md", MilestoneTests.REGISTER)
        self.write("planning/TEST_PLAN.md", MilestoneTests.PLAN)
        digest = digest_entry(self.write(run, "{}\n"), self.root)["sha256"]
        checks = [
            {"id": identifier, "status": "pass", "evidence": [{"path": spelling, "sha256": digest}]}
            for identifier, spelling in zip(("T-OBJ-01", "T-OBJ-02"), spellings, strict=True)
        ]
        self.write(
            report, json.dumps({"schema": workflow.ACCEPTANCE_SCHEMA, "milestone": "M0", "checks": checks}) + "\n"
        )
        return self.milestone_event("complete", report)

    def test_a_citation_spelled_in_another_form_is_withdrawn_as_the_report_spells_it(self) -> None:
        report, run = MilestoneTests.REPORT, MilestoneTests.RUN
        spellings = (f"./{run}", run.replace("/", "//", 1), run.replace("/", "/./", 1), f"{run}/")
        for number, spelling in enumerate(spellings):
            with self.subTest(spelling):
                self.root = make_tree(self.base / f"spelling-{number}")
                completion = self.complete_m0_citing(spelling, spelling)
                self.milestone_event("in_progress")
                self.write(run, '{"value": "must not stay"}\n')
                changed = f"the acceptance report {report} cites a file that changed after it was recorded: {spelling}"
                self.assertIn(f"planning/events/{completion.name}: {changed}\n", self.check_output()[1])
                # --path in normalized form finds the citation; the withdrawal keeps the report's own spelling.
                withdrawal = self.citation_withdrawn(report, run)
                cited = json.loads((self.root / report).read_text(encoding="ascii"))["checks"][0]["evidence"][0]
                self.assertEqual(cited["path"], spelling)
                self.assertEqual(load_event(withdrawal)["withdraws"], {"report": report, **cited})
                code, out = self.check_output()
                self.assertEqual(code, 0, out)
                # The report's own spelling finds the same citation, which is withdrawn already.
                err = self.refused("--kind", "withdrawal", "--cited-by", report, "--path", spelling, "--summary", "x")
                self.assertEqual(
                    err, f"error: the citation of {run} in {report} was already withdrawn by {withdrawal.stem}\n"
                )

    def test_a_file_cited_in_two_spellings_is_two_citations_and_each_is_withdrawn_once(self) -> None:
        report, run = MilestoneTests.REPORT, MilestoneTests.RUN
        completion = self.complete_m0_citing(f"./{run}", run)
        self.milestone_event("in_progress")
        self.write(run, '{"value": "must not stay"}\n')
        changed = f"the acceptance report {report} cites a file that changed after it was recorded"
        out = self.check_output()[1]
        for spelling in (f"./{run}", run):
            self.assertIn(f"planning/events/{completion.name}: {changed}: {spelling}\n", out)
        first = self.citation_withdrawn(report, run)
        self.assertEqual(load_event(first)["withdraws"]["path"], f"./{run}")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"planning/events/{completion.name}: {changed}: {run}\n", out)
        self.assertNotIn(f"{changed}: ./{run}", out)
        second = self.citation_withdrawn(report, f"./{run}")
        self.assertEqual(load_event(second)["withdraws"]["path"], run)
        code, out = self.check_output()
        self.assertEqual(code, 0, out)
        err = self.refused("--kind", "withdrawal", "--cited-by", report, "--path", run, "--summary", "x")
        self.assertEqual(err, f"error: the citation of {run} in {report} was already withdrawn by {first.stem}\n")

    def test_a_report_pinned_again_after_a_citation_withdrawal_holds_that_citation_again(self) -> None:
        report, run = MilestoneTests.REPORT, MilestoneTests.RUN
        completion = self.complete_m0()
        self.milestone_event("in_progress")
        self.citation_withdrawn(report, run)
        later = self.pin("note", report)
        self.write(run, '{"result": "failed"}\n')
        code, out = self.check_output()
        self.assertEqual(code, 1)
        changed = f"the acceptance report {report} cites a file that changed after it was recorded: {run}"
        self.assertIn(f"planning/events/{later.name}: {changed}\n", out)
        self.assertNotIn(f"planning/events/{completion.name}: {changed}", out)

    def test_a_forged_citation_withdrawal_that_lets_nothing_go_is_a_finding(self) -> None:
        report, run = MilestoneTests.REPORT, MilestoneTests.RUN
        completion = self.complete_m0()
        detail = {"report": report, "path": run, "sha256": digest_entry(self.root / run, self.root)["sha256"]}
        self.write(run, '{"result": "failed"}\n')
        holds = "only a completion that a later event of its milestone replaced, or a withdrawn pin, lets a citation go"
        cases: dict[str, tuple[dict[str, object], dict[str, Any]]] = {
            f"withdraws {run} cited by {report}, which {completion.stem} pins; {holds}": (detail, {}),
            f"withdraws {run} cited by {report}, which no earlier event in its chain pins": (detail, {"previous": []}),
        }
        for problem, (withdraws, fields) in cases.items():
            with self.subTest(problem):
                forged = forge_event(self.root, "withdrawal", withdraws=withdraws, **fields)
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn("PASS  ledger\n", out)
                self.assertIn(f"planning/events/{forged.name}: {problem}\n", out)
                changed = f"the acceptance report {report} cites a file that changed after it was recorded: {run}"
                self.assertIn(f"planning/events/{completion.name}: {changed}\n", out)
                forged.unlink()

    def test_only_the_withdrawn_pin_is_released(self) -> None:
        first_file = self.write("planning/evidence/a.json", "{}\n")
        second_file = self.write("planning/evidence/b.json", "{}\n")
        both = self.pin("note", "planning/evidence/a.json", "planning/evidence/b.json")
        later = self.pin("change", "planning/evidence/a.json")
        self.withdrawn(both.stem, "planning/evidence/a.json")
        first_file.write_text('{"changed": true}\n', encoding="ascii")
        second_file.write_text('{"changed": true}\n', encoding="ascii")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        changed = "referenced file changed after it was recorded"
        self.assertIn(f"planning/events/{both.name}: {changed}: planning/evidence/b.json\n", out)
        self.assertIn(f"planning/events/{later.name}: {changed}: planning/evidence/a.json\n", out)
        self.assertNotIn(f"planning/events/{both.name}: {changed}: planning/evidence/a.json\n", out)

    def test_a_withdrawal_stops_only_the_digest_comparison_of_its_pin(self) -> None:
        # The rules on where evidence lies still apply to a released pin; only its digest is no longer compared.
        under_build = self.write("planning/evidence/build/run.json", "{}\n")
        moment = dt.datetime(2026, 11, 19, 7, 0, tzinfo=dt.UTC)
        forged = forge_event(self.root, at=moment, evidence=[digest_entry(under_build, self.root)])
        self.withdrawn(forged.stem, "planning/evidence/build/run.json")
        under_build.write_text('{"changed": true}\n', encoding="ascii")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        expected = f"planning/events/{forged.name}: {UNDER_BUILD}: planning/evidence/build/run.json\n"
        self.assertIn(f"FAIL  evidence\n      {expected}", out)
        self.assertNotIn("changed after it was recorded", out)

    def test_a_withdrawal_never_releases_a_file_that_an_acceptance_report_cites(self) -> None:
        self.write(MilestoneTests.RUN, "{}\n")
        pinned = self.pin("change", MilestoneTests.RUN)
        self.complete_m0()
        self.withdrawn(pinned.stem, MilestoneTests.RUN)
        self.write(MilestoneTests.RUN, '{"result": "failed"}\n')
        code, out = self.check_output()
        self.assertEqual(code, 1)
        changed = f"changed after it was recorded: {MilestoneTests.RUN}"
        self.assertIn(f"the acceptance report {MilestoneTests.REPORT} cites a file that {changed}", out)
        self.assertIn(f"M0 is marked complete but check T-OBJ-01 cites evidence that {changed}", out)
        self.assertNotIn(f"planning/events/{pinned.name}: referenced file", out)

    def test_a_withdrawal_that_names_no_pin_it_may_release_is_a_finding(self) -> None:
        path = "planning/evidence/a.json"
        self.write(path, "{}\n")
        first = self.pin("note", path)
        digest = load_event(first)["evidence"][0]["sha256"]
        self.write(path, '{"changed": true}\n')
        missing = "20261119T070000000000Z-note-0123456789"
        cases: dict[str, tuple[dict[str, object], dict[str, Any]]] = {
            f"withdraws {path} from {first.stem} with a digest other than the one {first.stem} pinned": (
                {"event": first.stem, "path": path, "sha256": ZERO_DIGEST},
                {},
            ),
            f"withdraws planning/evidence/b.json from {first.stem}, which does not pin it": (
                {"event": first.stem, "path": "planning/evidence/b.json", "sha256": digest},
                {},
            ),
            f"withdraws a pin of {missing}, which is not an event in the ledger": (
                {"event": missing, "path": path, "sha256": digest},
                {},
            ),
            f"withdraws a pin of {first.stem}, which is not earlier in its chain": (
                {"event": first.stem, "path": path, "sha256": digest},
                {"previous": []},
            ),
        }
        for problem, (detail, fields) in cases.items():
            with self.subTest(problem):
                forged = forge_event(self.root, "withdrawal", withdraws=detail, **fields)
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn("PASS  ledger\n", out)
                self.assertIn(f"planning/events/{forged.name}: {problem}\n", out)
                # The pin is not released, so the changed file is still reported.
                self.assertIn(f"planning/events/{first.name}: referenced file changed after it was recorded", out)
                forged.unlink()

    def test_a_forged_withdrawal_of_a_milestone_completion_is_judged_by_its_own_chain(self) -> None:
        completion = self.complete_m0()
        detail = {"event": completion.stem, **load_event(completion)["evidence"][0]}
        early = forge_event(
            self.root, "withdrawal", at=stamp_moment(completion) + dt.timedelta(microseconds=1), withdraws=detail
        )
        problem = (
            f"withdraws a pin of {completion.stem}, which completes a milestone that no later event of that "
            "milestone in its chain replaces; such a pin is never withdrawn"
        )
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  evidence\n      planning/events/{early.name}: {problem}\n", out)
        # A reopen written after it does not make it valid; a withdrawal written after the reopen is.
        self.milestone_event("in_progress")
        late = forge_event(self.root, "withdrawal", withdraws=detail)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  evidence\n      planning/events/{early.name}: {problem}\n", out)
        self.assertNotIn(f"planning/events/{late.name}: withdraws", out)
        self.assertEqual(workflow.withdrawn_pins(self.root), {(completion.stem, detail["path"], detail["sha256"])})

    def test_the_seal_shape_and_chain_of_a_withdrawal_are_checked_like_any_event(self) -> None:
        path = "planning/evidence/a.json"
        self.write(path, "{}\n")
        first = self.pin("note", path)
        detail = {"event": first.stem, "path": path, "sha256": load_event(first)["evidence"][0]["sha256"]}
        shapes: dict[str, dict[str, Any]] = {
            "no withdraws field": {"withdraws": ABSENT},
            "a field too many": {"withdraws": {**detail, "reason": "x"}},
            "an id that is not an event id": {"withdraws": {**detail, "event": "latest"}},
            "a path outside the assignment": {"withdraws": {**detail, "path": "../a.json"}},
            "evidence of its own": {"withdraws": detail, "evidence": [digest_entry(self.root / path, self.root)]},
        }
        for label, fields in shapes.items():
            with self.subTest(label):
                forged = forge_event(self.root, "withdrawal", **fields)
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"FAIL  ledger\n      planning/events/{forged.name}: {workflow.WITHDRAWAL_SHAPE}\n", out)
                forged.unlink()
        withdrawal = self.withdrawn(first.stem, path)
        self.write(path, '{"changed": true}\n')
        self.assertEqual(self.check_output()[0], 0)
        original = withdrawal.read_text(encoding="ascii")
        withdrawal.write_text(original.replace(self.REASON, "Another reason"), encoding="ascii")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn(
            f"planning/events/{withdrawal.name}: the seal does not match the content; the event was edited", out
        )
        withdrawal.write_text(original, encoding="ascii")
        later = self.record("Written after the withdrawal")
        withdrawal.unlink()
        code, out = self.check_output()
        self.assertEqual(code, 1)
        missing = f"the predecessor {withdrawal.stem} is missing; an event was deleted or renamed"
        self.assertIn(f"planning/events/{later.name}: {missing}", out)
        self.assertIn(f"planning/events/{first.name}: referenced file changed after it was recorded: {path}", out)


class RecordFormatTests(TreeCase):
    ADR = decision_text("0001")
    PROMPT = (
        "# Start\n\n"
        "- Captured at (UTC): 2026-11-19T07:00:00Z\n- Source: owner\n- Capture mode: translation\n- Milestone: M0\n\n"
        "## Translated request\n\ntext\n\n## Agent interpretation\n\ntext\n"
    )

    def link_decision(self, name: str) -> None:
        self.write("planning/README.md", f"# Planning\n\n[0001](decisions/{name})\n")

    def test_well_formed_records_pass(self) -> None:
        self.write("planning/decisions/0001-example.md", self.ADR)
        self.link_decision("0001-example.md")
        self.write("planning/prompts/2026-11-19T070000Z-start.md", self.PROMPT)
        code, out = self.check_output()
        self.assertEqual(code, 0, out)

    def test_a_decision_needs_every_field_section_and_risk(self) -> None:
        self.link_decision("0001-example.md")
        for marker in (*workflow.ADR_FIELDS, *workflow.ADR_SECTIONS, *workflow.ADR_RISKS):
            with self.subTest(marker):
                self.write("planning/decisions/0001-example.md", self.ADR.replace(marker, "removed"))
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"missing: {marker}", out)

    def test_a_decision_status_starts_with_one_of_the_five_words(self) -> None:
        self.link_decision("0001-example.md")
        accepted = ("proposed", "open; awaits the owner", "accepted.", "superseded by ADR 0002", "rejected")
        for status in accepted:
            with self.subTest(status):
                self.write("planning/decisions/0001-example.md", decision_text("0001", status))
                code, out = self.check_output()
                self.assertEqual(code, 0, out)
        for status in ("pending", "Accepted", "accepted-in-part", "partly accepted", ""):
            with self.subTest(status):
                self.write("planning/decisions/0001-example.md", decision_text("0001", status))
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"planning/decisions/0001-example.md: {workflow.STATUS_MESSAGE}", out)
        self.assertIn("proposed, open, accepted, superseded, rejected", workflow.STATUS_MESSAGE)

    def test_every_text_file_outside_planning_is_covered_in_any_letter_case(self) -> None:
        earlier = "../" + "Assignment" + str(3) + "/src"
        for name in ("deploy/Dockerfile.gate", "requirements.txt", "db/schema.sql", "run"):
            with self.subTest(name):
                path = self.write(name, f"# see {earlier}\n")
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"{name}: line 1: path into an earlier assignment", out)
                path.unlink()
        self.write("docs/history.md", f"Lessons were taken from {earlier}.\n")
        self.assertEqual(self.check_output()[0], 0)

    def test_a_link_takes_effect_only_from_an_accepted_later_record(self) -> None:
        names = ["0002-b.md", "0005-carrier.md"]
        self.write("planning/README.md", "# Planning\n\n" + " ".join(f"decisions/{name}" for name in names) + "\n")
        self.write("planning/decisions/0002-b.md", decision_text("0002"))
        cases = {
            "carrier is only proposed": ("proposed", "- Accepts: ADR 0002"),
            "carrier is rejected": ("rejected", "- Accepts: ADR 0002"),
            "target does not exist": ("accepted", "- Accepts: ADR 0003"),
            "target is not earlier": ("accepted", "- Supersedes: ADR 0005"),
        }
        for label, (status, line) in cases.items():
            with self.subTest(label):
                self.write("planning/decisions/0005-carrier.md", decision_text("0005", status, line))
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"planning/decisions/0005-carrier.md: {workflow.LINK_EFFECT_MESSAGE}", out)
                self.assertNotEqual(workflow.decision_states(self.root)["0002"], "accepted")
        self.write("planning/decisions/0005-carrier.md", decision_text("0005", "accepted", "- Accepts: ADR 0002"))
        self.assertEqual(self.check_output()[0], 0)
        self.assertEqual(workflow.decision_states(self.root)["0002"], "accepted")

    def test_a_line_that_accepts_or_supersedes_names_decision_numbers(self) -> None:
        names = ["0002-b.md", "0003-c.md", "0004-d.md", "0009-carrier.md"]
        self.write("planning/README.md", "# Planning\n\n" + " ".join(f"decisions/{name}" for name in names) + "\n")
        for name in names[:3]:
            self.write(f"planning/decisions/{name}", decision_text(name[:4]))
        for line in ("- Accepts: ADR 0002", "- Accepts: ADR 0002, 0003, ADR 0004.", "- Supersedes: ADR 0002,\n  0003"):
            with self.subTest(line):
                self.write("planning/decisions/0009-carrier.md", decision_text("0009", "accepted", line))
                code, out = self.check_output()
                self.assertEqual(code, 0, out)
        for line in ("- Accepts: 0002", "- Accepts: ADR 0002 and ADR 0003", "- Supersedes: none"):
            with self.subTest(line):
                self.write("planning/decisions/0009-carrier.md", decision_text("0009", "accepted", line))
                code, out = self.check_output()
                self.assertEqual(code, 1)
                verb = line.split(":")[0][2:]
                self.assertIn(f"the {verb} line must read '- {verb}: ADR NNNN'", out)

    def test_a_decision_needs_its_number_in_the_title_and_an_index_link(self) -> None:
        self.write("planning/decisions/0001-example.md", self.ADR.replace("# ADR 0001:", "# ADR 0002:"))
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("the first line must start with '# ADR 0001: '", out)
        self.assertIn("not linked from the decision index", out)

    def test_decision_numbers_are_unique_and_names_are_checked(self) -> None:
        self.write("planning/decisions/0001-example.md", self.ADR)
        self.write("planning/decisions/0001-other.md", self.ADR)
        self.write("planning/decisions/Draft.md", "x\n")
        self.write("planning/README.md", "# Planning\n\ndecisions/0001-example.md decisions/0001-other.md\n")
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("decision number 0001 is also used by 0001-example.md", out)
        self.assertIn("decision files are named NNNN-kebab-case.md", out)

    def test_a_prompt_record_needs_every_field_and_section(self) -> None:
        for marker in (*workflow.PROMPT_FIELDS, *workflow.PROMPT_SECTIONS):
            with self.subTest(marker):
                self.write("planning/prompts/2026-11-19T070000Z-start.md", self.PROMPT.replace(marker, "removed"))
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertIn(f"missing: {marker}", out)

    def test_captured_at_must_be_one_clock_reading(self) -> None:
        self.link_decision("0001-example.md")
        for label, value in {"estimate": "about 07:00 UTC", "offset form": "2026-11-19T07:00:00+00:00"}.items():
            with self.subTest(label):
                self.write("planning/decisions/0001-example.md", self.ADR.replace("2026-11-19T07:00:00Z", value))
                self.write(
                    "planning/prompts/2026-11-19T070000Z-start.md", self.PROMPT.replace("2026-11-19T07:00:00Z", value)
                )
                code, out = self.check_output()
                self.assertEqual(code, 1)
                self.assertEqual(out.count(workflow.CAPTURED_AT_MESSAGE), 2)

    def test_a_prompt_record_name_must_match_its_captured_time(self) -> None:
        self.write("planning/prompts/2026-11-19T070001Z-start.md", self.PROMPT)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("the file name does not carry the Captured at (UTC) time", out)

    def test_a_prompt_record_name_carries_a_utc_time(self) -> None:
        self.write("planning/prompts/start.md", self.PROMPT)
        code, out = self.check_output()
        self.assertEqual(code, 1)
        self.assertIn("prompt records are named", out)


class TraceTests(TreeCase):
    REQUIREMENTS = (
        "# Requirements\n\n"
        "| ID | Clause | Requirement | Kind | Applies |\n| --- | --- | --- | --- | --- |\n"
        "| OBJ-01 | quote | First | must | always |\n"
        "| FEAT-02 | quote | Second | must | selected feature |\n"
        "| FEAT-03 | quote | Third | must | not selected, see ADR 0004 |\n"
        "| LLM-01 | quote | A reference fact | info | always |\n"
        "| A2A-01 | quote | An area code with a digit | must | not selected (ADR 0004) |\n"
    )
    PLAN = (
        "# Test plan\n\n"
        "| ID | Check | Milestone | Requirements |\n| --- | --- | --- | --- |\n"
        "| T-OBJ-01 | review | M0 | OBJ-01 |\n"
        "| GV-01 | grader view | M1 | FEAT-02, OBJ-01 |\n"
    )
    OTHER_TABLE = "\nText between two tables.\n\n| Area | Rows |\n| --- | --- |\n| OBJ | 1 |\n| FEAT | 2 |\n"

    def setUp(self) -> None:
        super().setUp()
        self.decide("0004", "accepted")

    def decide(self, number: str, status: str, *header: str) -> None:
        """Write the decision record with this number; the exemptions of the register cite ADR 0004."""
        self.write(f"planning/decisions/{number}-example.md", decision_text(number, status, *header))

    def write_both(self, requirements: str | None = None, plan: str | None = None) -> None:
        self.write("planning/REQUIREMENTS.md", self.REQUIREMENTS if requirements is None else requirements)
        self.write("planning/TEST_PLAN.md", self.PLAN if plan is None else plan)

    def trace_output(self) -> tuple[int, str]:
        code, out, _err = run_cli(self.root, "trace")
        return code, out

    def test_missing_requirements_file_is_a_gap(self) -> None:
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        self.assertIn("planning/REQUIREMENTS.md is missing", out)

    def test_missing_test_plan_is_a_gap(self) -> None:
        self.write("planning/REQUIREMENTS.md", self.REQUIREMENTS)
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        self.assertIn("requirements: 5 (2 exempt by decision, 1 informational)", out)
        self.assertIn("planning/TEST_PLAN.md is missing", out)

    def test_complete_coverage_passes(self) -> None:
        self.write_both()
        code, out = self.trace_output()
        self.assertEqual(code, 0, out)
        self.assertIn("checks: 2", out)
        self.assertIn("traceability: complete", out)

    def test_each_kind_of_gap_is_named(self) -> None:
        cases = {
            "requirement FEAT-02 has no check": (self.REQUIREMENTS, self.PLAN.replace("FEAT-02, ", "")),
            "check GV-01 cites unknown requirement FEAT-09": (
                self.REQUIREMENTS,
                self.PLAN.replace("FEAT-02", "FEAT-09"),
            ),
            "check GV-01 names unknown milestone M7": (self.REQUIREMENTS, self.PLAN.replace("| M1 |", "| M7 |")),
            "check T-OBJ-01 has no milestone": (self.REQUIREMENTS, self.PLAN.replace("| M0 |", "|  |")),
            "check T-OBJ-01 covers no requirement": (
                self.REQUIREMENTS,
                self.PLAN.replace("| M0 | OBJ-01 |", "| M0 |  |"),
            ),
            "check T-OBJ-01 is defined more than once": (
                self.REQUIREMENTS,
                self.PLAN + "| T-OBJ-01 | again | M0 | OBJ-01 |\n",
            ),
            "requirement OBJ-01 is defined more than once": (
                self.REQUIREMENTS + "| OBJ-01 | q | Again | must | always |\n",
                self.PLAN,
            ),
            "requirement LLM-01 has no check": (
                self.REQUIREMENTS.replace("| A reference fact | info |", "| Now an obligation | must |"),
                self.PLAN,
            ),
            "requirement FEAT-03 is exempt without naming the decision": (
                self.REQUIREMENTS.replace("not selected, see ADR 0004", "not selected"),
                self.PLAN,
            ),
            "check GV-01 needs Milestone and Requirements cells": (
                self.REQUIREMENTS,
                self.PLAN.replace("| GV-01 | grader view | M1 | FEAT-02, OBJ-01 |", "| GV-01 | grader view |"),
            ),
        }
        for expected, (requirements, plan) in cases.items():
            with self.subTest(expected):
                self.write_both(requirements, plan)
                code, out = self.trace_output()
                self.assertEqual(code, 1)
                self.assertIn(expected, out)

    def test_an_exemption_needs_a_decision_record_that_is_accepted(self) -> None:
        self.write_both()
        states = {
            "proposed; awaits the owner": "is proposed, not accepted",
            "open": "is open, not accepted",
            "rejected": "is rejected, not accepted",
            "superseded": "is superseded, not accepted",
            "decided": "is without a valid status, not accepted",
        }
        for status, expected in states.items():
            with self.subTest(status):
                self.decide("0004", status)
                code, out = self.trace_output()
                self.assertEqual(code, 1)
                self.assertIn(f"GAP   ADR 0004 {expected}; it exempts 2 requirement rows\n", out)
                self.assertIn("traceability: 1 gaps", out)
                self.assertIn("requirements: 5 (2 exempt by decision, 1 informational)", out)

    def test_an_exemption_that_cites_a_missing_record_is_a_gap(self) -> None:
        self.write_both(self.REQUIREMENTS.replace("not selected (ADR 0004)", "not selected (ADR 9999)"))
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        expected = "ADR 9999 does not exist under planning/decisions; it exempts 1 requirement row (first: A2A-01)"
        self.assertIn(f"GAP   {expected}\n", out)
        self.assertIn("traceability: 1 gaps", out)

    def test_later_records_accept_and_supersede_earlier_ones(self) -> None:
        extra = "| HYB-01 | quote | Fourth | must | not applicable (ADR 0005): no router |\n"
        self.write_both(self.REQUIREMENTS + extra)
        self.decide("0004", "proposed")
        self.decide("0005", "open")
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        self.assertIn("ADR 0004 is proposed, not accepted; it exempts 2 requirement rows", out)
        self.assertIn("ADR 0005 is open, not accepted; it exempts 1 requirement row\n", out)
        self.decide("0006", "proposed", "- Accepts: ADR 0004,\n  0005")
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        self.assertIn("ADR 0004 is proposed, not accepted", out)
        self.decide("0006", "accepted", "- Accepts: ADR 0004,\n  0005")
        code, out = self.trace_output()
        self.assertEqual(code, 0, out)
        self.decide("0007", "proposed", "- Supersedes: ADR 0004")
        self.assertEqual(self.trace_output()[0], 0)
        self.decide("0007", "accepted", "- Supersedes: ADR 0004")
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        self.assertIn("GAP   ADR 0004 is superseded, not accepted; it exempts 2 requirement rows\n", out)
        self.assertIn("traceability: 1 gaps", out)

    def test_a_link_line_counts_only_in_the_header_of_a_record(self) -> None:
        self.write_both()
        self.decide("0004", "proposed")
        body = decision_text("0006", "accepted") + "\nAn example of the line:\n\n- Accepts: ADR 0004\n"
        self.write("planning/decisions/0006-example.md", body)
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        self.assertIn("ADR 0004 is proposed, not accepted", out)

    def test_a_row_with_a_mistyped_id_is_a_gap(self) -> None:
        requirements = (
            self.REQUIREMENTS
            + "| OBJ-2 | quote | A number that is too short | must | always |\n"
            + "| Obj-03 | quote | Lower case | must | always |\n"
            + "| `OBJ-05` | quote | Code formatting | must | always |\n"
            + self.OTHER_TABLE
            + "\n| ID | Meaning |\n| --- | --- |\n| TI | Technical Implementation |\n"
        )
        plan = (
            self.PLAN
            + "| T-OBJ-2 | short | M0 | OBJ-01 |\n"
            + "| t-obj-03 | lower | M0 | OBJ-01 |\n"
            + f"| GV-0{chr(0x661)} | a digit that is not ASCII | M0 | OBJ-01 |\n"
            + self.OTHER_TABLE
            + "\n| ID | Note |\n| --- | --- |\n| later | A table of ids without the two columns |\n"
        )
        self.write_both(requirements, plan)
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        for cell in ("'OBJ-2'", "'Obj-03'", "'`OBJ-05`'"):
            self.assertIn(f"GAP   unrecognized id in planning/REQUIREMENTS.md: {cell}\n", out)
        for cell in ("'T-OBJ-2'", "'t-obj-03'", "'GV-0\\u0661'"):
            self.assertIn(f"GAP   unrecognized id in planning/TEST_PLAN.md: {cell}\n", out)
        self.assertIn("requirements: 5 (2 exempt by decision, 1 informational)", out)
        self.assertIn("checks: 2", out)
        self.assertIn("traceability: 6 gaps", out)
        self.assertTrue(out.isascii())

    def test_trace_is_read_only(self) -> None:
        self.write_both()
        before = snapshot(self.root)
        self.trace_output()
        self.assertEqual(snapshot(self.root), before)

    def test_a_check_that_cites_only_rows_out_of_scope_by_an_accepted_decision_is_retired_not_a_gap(self) -> None:
        requirements = (
            self.REQUIREMENTS
            + "| CU-02 | quote | A fact about a feature not chosen | info | not applicable (ADR 0005) |\n"
        )
        plan = (
            self.PLAN
            + "| T-A2A-01 | a2a | M1 | A2A-01 |\n"
            + "| T-FEAT-03 | two rows out of scope | M1 | FEAT-03, A2A-01 |\n"
            + "| T-CU-02 | an informational row out of scope | M1 | CU-02 |\n"
        )
        self.decide("0005", "accepted")
        self.write_both(requirements, plan)
        code, out = self.trace_output()
        self.assertEqual(code, 0, out)
        self.assertIn("checks: 5 (3 retired by decision)\n", out)
        reason = "every requirement it cites is out of scope by"
        self.assertIn(f"RETIRED T-A2A-01: {reason} ADR 0004; settle it as waived\n", out)
        self.assertIn(f"RETIRED T-CU-02: {reason} ADR 0005; settle it as waived\n", out)
        self.assertIn(f"RETIRED T-FEAT-03: {reason} ADR 0004; settle it as waived\n", out)
        report = workflow.trace(self.root)
        self.assertEqual(report.retired, (("T-A2A-01", ("0004",)), ("T-CU-02", ("0005",)), ("T-FEAT-03", ("0004",))))
        self.assertIn("traceability: complete", out)

    def test_a_check_that_also_cites_a_row_in_scope_is_an_ordinary_check(self) -> None:
        self.write_both(plan=self.PLAN + "| T-A2A-02 | mixed | M1 | A2A-01, OBJ-01 |\n")
        code, out = self.trace_output()
        self.assertEqual(code, 0, out)
        self.assertNotIn("RETIRED", out)
        self.assertIn("checks: 3\n", out)
        self.assertEqual(workflow.trace(self.root).retired, ())

    def test_a_check_is_retired_only_by_a_decision_that_is_accepted(self) -> None:
        self.write_both(plan=self.PLAN + "| T-A2A-01 | a2a | M1 | A2A-01 |\n")
        self.decide("0004", "proposed")
        code, out = self.trace_output()
        self.assertEqual(code, 1)
        self.assertNotIn("RETIRED", out)
        self.assertIn("GAP   ADR 0004 is proposed, not accepted; it exempts 2 requirement rows\n", out)
        self.assertEqual(workflow.trace(self.root).retired, ())


class ParsingTests(unittest.TestCase):
    def test_the_parser_registers_exactly_the_listed_commands(self) -> None:
        parser = workflow.build_parser()
        (commands,) = [item for item in parser._actions if isinstance(item, argparse._SubParsersAction)]
        self.assertEqual(sorted(commands.choices), sorted(workflow.COMMANDS))
        minimal = {
            "status": [],
            "check": [],
            "trace": [],
            "record": ["--kind", "note", "--summary", "x"],
            "milestone": ["--id", "M0", "--status", "pending", "--summary", "x"],
            "run": ["--label", "x", "--", "true"],
        }
        self.assertEqual(set(minimal), set(workflow.COMMANDS))
        for name, arguments in minimal.items():
            with self.subTest(name):
                self.assertEqual(parser.parse_args([name, *arguments]).command_name, name)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            parser.parse_args(["publish"])

    def test_the_options_of_a_withdrawal_and_of_a_base_are_parsed(self) -> None:
        parser = workflow.build_parser()
        withdrawal = ["record", "--kind", "withdrawal", "--withdraws", "E", "--path", "P", "--summary", "S"]
        parsed = parser.parse_args(withdrawal)
        self.assertEqual((parsed.kind, parsed.withdraws, parsed.path, parsed.evidence), ("withdrawal", "E", "P", []))
        citation = ["record", "--kind", "withdrawal", "--cited-by", "R", "--path", "P", "--summary", "S"]
        parsed = parser.parse_args(citation)
        self.assertEqual((parsed.cited_by, parsed.withdraws, parsed.path), ("R", None, "P"))
        plain = parser.parse_args(["record", "--kind", "note", "--summary", "S"])
        self.assertEqual((plain.withdraws, plain.cited_by, plain.path), (None, None, None))
        self.assertEqual(parser.parse_args(["check", "--base", "origin/main"]).base, "origin/main")
        self.assertIsNone(parser.parse_args(["check"]).base)
        self.assertIn("withdrawal", workflow.RECORD_KINDS)
        self.assertIn("withdrawal", workflow.EVENT_KINDS)

    def test_text_that_is_not_utf8_is_stored_with_a_backslash_escape_that_strict_json_accepts(self) -> None:
        cases = {
            "work" + chr(0xDCFF): "work\\xff",  # the byte 0xff, as Git output decodes it
            "a" + chr(0xDCC3) + "(": "a\\xc3(",  # a byte that starts a sequence, then a plain character
            "a" + chr(0xD800): "a\\ud800",  # half of a pair that no byte stands for
            "caf" + chr(0xE9): "caf" + chr(0xE9),
            "main": "main",
        }
        for text, expected in cases.items():
            with self.subTest(ascii(text)):
                self.assertEqual(workflow.storable(text), expected)
                self.assertEqual(workflow.strict_json(json.dumps({"branch": expected})), {"branch": expected})

    def test_table_rows_skip_separators_and_keep_escaped_pipes(self) -> None:
        text = "| ID | Text |\n| :--- | ---: |\n| A-01 | one \\| two |\nnot a row\n"
        self.assertEqual(workflow.table_rows(text), [["ID", "Text"], ["A-01", "one \\| two"]])

    def test_tables_are_separated_by_any_line_that_is_not_a_row(self) -> None:
        text = "| ID | Text |\n| --- | --- |\n| A-01 | one |\n\n| Area | Rows |\n| --- | --- |\n| A | 1 |\n"
        self.assertEqual(workflow.tables(text), [[["ID", "Text"], ["A-01", "one"]], [["Area", "Rows"], ["A", "1"]]])

    def test_staged_paths_that_no_export_can_hold_apart_are_named(self) -> None:
        def entries(*paths: str) -> list[workflow.IndexEntry]:
            return [workflow.IndexEntry("100644", "0" * 40, path) for path in paths]

        self.assertIsNone(workflow.export_conflict(entries("docs/a.md", "docs/b.md", "notes/a.md")))
        conflicts = {
            (
                "Config.txt",
                "config.txt",
            ): "the index holds paths that differ only in letter case: Config.txt and config.txt",
            ("Docs", "docs/x.md"): "the index holds paths that differ only in letter case: Docs and docs",
            ("docs", "docs/x.md"): "the index holds docs both as a file and as a directory",
        }
        for paths, expected in conflicts.items():
            with self.subTest(paths):
                self.assertEqual(workflow.export_conflict(entries(*paths)), expected)

    def test_identifiers_are_matched_whole_so_a_final_line_feed_never_passes(self) -> None:
        self.assertFalse(workflow.is_digest_entry({"path": "planning/evidence/a.json", "sha256": ZERO_DIGEST + "\n"}))
        self.assertTrue(workflow.is_digest_entry({"path": "planning/evidence/a.json", "sha256": ZERO_DIGEST}))

    def test_seal_ignores_only_the_seal_field(self) -> None:
        event = {"kind": "note", "summary": "x"}
        sealed = {**event, "seal": "anything"}
        self.assertEqual(workflow.compute_seal(event), workflow.compute_seal(sealed))
        self.assertNotEqual(workflow.compute_seal(event), workflow.compute_seal({**event, "summary": "y"}))


if __name__ == "__main__":
    unittest.main()
