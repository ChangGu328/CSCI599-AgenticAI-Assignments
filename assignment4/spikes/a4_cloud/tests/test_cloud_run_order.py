"""The run-order comparison offline: the order of the spike runs in the ledger and in time, the two
services and their CPU allocation. Every ledger event and record here is a synthetic test double
written to a temporary directory; the real ledger and the real records are never read.

Checks: T-DEP-02
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import io
import json
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from cloudspike import names, run_order
from cloudspike.run_order import A1_PROBE_LABEL, A4_PROBE_LABELS, A8_PROBE_LABEL, CHECK_ID, SCHEMA, main

START = datetime(2030, 1, 2, 10, 0, tzinfo=UTC)  # synthetic
RECORDED_AT = "2030-01-02T12:00:00Z"  # synthetic
DESK, GATE = names.SERVICES
OTHER = "csci599-a4-spike-other"  # synthetic: a service that no spike created
LEDGER, TIME, SERVICES, CPU = (
    "a4-event-precedes-a1-and-a8-in-the-ledger",
    "a4-run-ended-before-a1-and-a8-started",
    "same-two-services",
    "cpu-only-during-requests",
)
# A walk of previous links looks each event up at most once, so a run of the check that makes more
# lookups than this has a walk that never ends; the test then fails instead of hanging.
LOOKUP_LIMIT = 1000


def at(minutes: int, seconds: float = 0.0) -> datetime:
    """A synthetic moment, minutes and seconds after START."""
    return START + timedelta(minutes=minutes, seconds=seconds)


def whole(moment: datetime) -> str:
    """A record's timestamp: whole seconds, cut and not rounded, as the probes write it."""
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def precise(moment: datetime) -> str:
    """A ledger timestamp, with microseconds."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def description(service: str, revision: int) -> dict[str, Any]:
    """A service summary as the probes keep it, cut to a few fields."""
    return {
        "name": service,
        "cpu_throttling": "true",
        "min_scale": None,
        "max_scale": "2",
        "latest_ready_revision": f"{service}-{revision:05d}-abc",
        "startup_cpu_boost": "true",
    }


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Scenario:
    """A synthetic ledger and its records: a deploy, a first A-4 run that failed its gate, a redeploy,
    the passing A-4 run, A-1, A-8 and a teardown, chained in that order. A record's start is cut to
    whole seconds, so it can precede the start of its run event by a fraction of a second, as in a
    live run; the matching tolerance covers that."""

    def __init__(self) -> None:
        self.events: dict[str, dict[str, Any]] = {}
        self.records: dict[str, dict[str, Any]] = {}
        self._serial = 0
        self.note("genesis", at(0), [])
        self.run("deploy", "m1-a4-deploy", at(1), at(17, 0.5), ["genesis"])
        self.run("a4-first", A4_PROBE_LABELS[0], at(18, 0.869), at(38, 28.712), ["deploy"], exit_code=3)
        self.run("redeploy", "m1-a4-redeploy", at(60), at(63, 13.037), ["a4-first"])
        self.run("a4", A4_PROBE_LABELS[1], at(64, 0.017), at(84, 27.522), ["redeploy"])
        self.run("a1", A1_PROBE_LABEL, at(84, 57.044), at(85, 37.87), ["a4"])
        self.run("a8", A8_PROBE_LABEL, at(85, 59.188), at(87, 9.163), ["a1"])
        self.run("teardown", "m1-cloud-teardown", at(88), at(90, 23.309), ["a8"])
        self.record("a4-first", "A-4", at(18, 1), at(38, 28), passed=False)
        self.record("a4", "A-4", at(64), at(84, 27))
        self.record("a1", "A-1", at(84, 57), at(85, 37), after=True)
        self.record("a8", "A-8", at(85, 59), at(87, 9))

    def _new_id(self, kind: str, recorded: datetime) -> str:
        self._serial += 1
        return f"{recorded.strftime('%Y%m%dT%H%M%S%fZ')}-{kind}-{self._serial:010x}"

    def _ids(self, previous: list[str]) -> list[str]:
        return [self.events[name]["id"] for name in previous]

    def note(self, name: str, recorded: datetime, previous: list[str]) -> None:
        self.events[name] = {
            "id": self._new_id("note", recorded),
            "kind": "note",
            "previous": self._ids(previous),
            "recorded_at_utc": precise(recorded),
            "schema": "a4-ledger/1",
            "summary": "A synthetic note",
        }

    def run(
        self, name: str, label: str, start: datetime, end: datetime, previous: list[str], exit_code: int = 0
    ) -> None:
        """A run event as `workflow.py run` writes it: recorded when the run ended, with its duration.
        The duration keeps microseconds, finer than the milliseconds of workflow.py, so that a test can
        put an edge of the window at an exact moment."""
        self.events[name] = {
            "id": self._new_id("run", end),
            "kind": "run",
            "previous": self._ids(previous),
            "recorded_at_utc": precise(end),
            "run": {
                "duration_seconds": round((end - start).total_seconds(), 6),
                "exit_code": exit_code,
                "label": label,
            },
            "schema": "a4-ledger/1",
            "summary": f"Run '{label}' exited with status {exit_code}",
        }

    def chain(self, name: str, *previous: str) -> None:
        """Points the event `name` at other events of the scenario instead."""
        self.events[name]["previous"] = self._ids(list(previous))

    def window(self, name: str) -> tuple[datetime, datetime]:
        """The start and the end of a run event, as the checker reads them."""
        event = self.events[name]
        end = datetime.strptime(event["recorded_at_utc"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
        return end - timedelta(seconds=event["run"]["duration_seconds"]), end

    def start(self, name: str, moment: datetime) -> None:
        """Moves the start of a run event; its end, and so its id, stay."""
        end = self.window(name)[1]
        self.events[name]["run"]["duration_seconds"] = round((end - moment).total_seconds(), 6)

    def rename(self, name: str, event_id: str) -> None:
        """Gives an event another id, and its file another name, and updates every event that names it."""
        old = self.events[name]["id"]
        self.events[name]["id"] = event_id
        for event in self.events.values():
            event["previous"] = [event_id if item == old else item for item in event["previous"]]

    def record(
        self,
        role: str,
        spike: str,
        started: datetime,
        finished: datetime,
        *,
        passed: bool = True,
        after: bool = False,
    ) -> None:
        """A probe's result file, cut to the fields the check reads and a few others."""
        data: dict[str, Any] = {
            "schema": "a4-spike-result/1",
            "spike": spike,
            "mode": "live",
            "complete": True,
            "started_at_utc": whole(started),
            "finished_at_utc": whole(finished),
            "services": [DESK, GATE],
            "service_descriptions": [description(DESK, 2), description(GATE, 2)],
            "gate": {"passed": passed, "conditions": []},
        }
        if after:  # A-1 describes the services again after its forced new revision of gate
            data["service_descriptions_after"] = [description(DESK, 2), description(GATE, 3)]
        self.records[role] = data

    def write(self, base: Path) -> dict[str, Path]:
        """Writes the events and the records under `base`, laid out as in the assignment directory."""
        events = base / "planning" / "events"
        evidence = base / "planning" / "evidence"
        events.mkdir(parents=True)
        evidence.mkdir(parents=True)
        for event in self.events.values():
            text = json.dumps(event, indent=2, sort_keys=True) + "\n"
            (events / f"{event['id']}.json").write_text(text, encoding="ascii")
        paths = {"events": events}
        for role, data in self.records.items():
            paths[role] = evidence / f"m1-{role}-result.json"
            paths[role].write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="ascii")
        return paths


def run_check(
    base: Path, paths: Mapping[str, Path], out: Path, *, first: bool = False, recorded_at: str = RECORDED_AT
) -> tuple[int, str]:
    """Runs the checker's command line on the scenario's files, with `base` as the assignment
    directory; returns the exit status and what it wrote to standard error."""
    argv = ["--events-dir", str(paths["events"]), "--a4", str(paths["a4"]), "--a1", str(paths["a1"])]
    argv.extend(["--a8", str(paths["a8"]), "--out", str(out), "--recorded-at", recorded_at])
    if first:
        argv.extend(["--a4-first", str(paths["a4-first"])])
    errors = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
        status = main(argv, assignment_dir=base)
    return status, errors.getvalue()


def evaluate(scenario: Scenario, *, first: bool = False) -> tuple[int, dict[str, Any] | None, str]:
    """Writes the scenario to a fresh temporary directory and runs the check there; returns the exit
    status, the comparison (None when nothing was written) and the error output."""
    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary).resolve()
        paths = scenario.write(base)
        out = base / "comparison" / "t-dep-02.json"
        status, errors = run_check(base, paths, out, first=first)
        comparison = json.loads(out.read_text(encoding="ascii")) if out.exists() else None
    return status, comparison, errors


def written(comparison: dict[str, Any] | None) -> dict[str, Any]:
    if comparison is None:
        raise AssertionError("the checker wrote no comparison")
    return comparison


def verdicts(comparison: dict[str, Any] | None) -> dict[str, bool]:
    return {condition["name"]: condition["passed"] for condition in written(comparison)["conditions"]}


def observed(comparison: dict[str, Any] | None, name: str) -> Any:
    return next(condition["observed"] for condition in written(comparison)["conditions"] if condition["name"] == name)


def all_but(failed: str) -> dict[str, bool]:
    """The verdicts when exactly one condition failed."""
    return {name: name != failed for name in (LEDGER, TIME, SERVICES, CPU)}


class CountedEvents(dict[str, run_order.Event]):
    """A test double of the ledger's events by id: it counts the lookups that the walks of previous
    links make and fails the test after LOOKUP_LIMIT of them."""

    def __init__(self, events: Mapping[str, run_order.Event]) -> None:
        super().__init__(events)
        self.lookups = 0

    def __getitem__(self, event_id: str) -> run_order.Event:
        self.lookups += 1
        if self.lookups > LOOKUP_LIMIT:
            raise AssertionError(f"more than {LOOKUP_LIMIT} event lookups: a walk of previous links does not end")
        return super().__getitem__(event_id)


@contextlib.contextmanager
def counted_lookups() -> Iterator[list[CountedEvents]]:
    """Runs the checker with the events of each ledger it loads in a CountedEvents; yields those."""
    load = run_order.load_ledger
    counted: list[CountedEvents] = []

    def load_counted(directory: Path, assignment_dir: Path) -> run_order.Ledger:
        ledger = load(directory, assignment_dir)
        counted.append(CountedEvents(ledger.events))
        return dataclasses.replace(ledger, events=counted[-1])

    with mock.patch.object(run_order, "load_ledger", load_counted):
        yield counted


class PassingTests(unittest.TestCase):
    def test_the_spike_order_passes_and_the_output_names_every_input(self) -> None:
        scenario = Scenario()
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            paths = scenario.write(base)
            out = base / "t-dep-02.json"
            status, errors = run_check(base, paths, out, first=True)
            self.assertEqual(status, 0, errors)
            text = out.read_text(encoding="ascii")
            comparison = json.loads(text)
            event_files = sorted(paths["events"].glob("*.json"))
            self.assertEqual(
                comparison["inputs"]["events"],
                {
                    "directory": "planning/events",
                    "files": [{"path": f"planning/events/{path.name}", "sha256": digest(path)} for path in event_files],
                },
            )
            self.assertEqual(
                [(item["role"], item["path"], item["sha256"]) for item in comparison["inputs"]["records"]],
                [
                    (role, f"planning/evidence/m1-{role}-result.json", digest(paths[role]))
                    for role in ("a4", "a1", "a8", "a4-first")
                ],
            )
        self.assertTrue(text.isascii())
        self.assertEqual(text, json.dumps(comparison, indent=2, sort_keys=True) + "\n")
        self.assertEqual((comparison["schema"], comparison["check_id"]), (SCHEMA, CHECK_ID))
        self.assertEqual(comparison["recorded_at_utc"], RECORDED_AT)
        module = Path(run_order.__file__).resolve()
        self.assertEqual(
            comparison["script"], {"path": "spikes/a4_cloud/cloudspike/run_order.py", "sha256": digest(module)}
        )
        self.assertTrue(comparison["passed"])
        self.assertEqual(verdicts(comparison), dict.fromkeys((LEDGER, TIME, SERVICES, CPU), True))
        self.assertEqual([condition["name"] for condition in comparison["conditions"]], [LEDGER, TIME, SERVICES, CPU])
        ids = {name: event["id"] for name, event in scenario.events.items()}
        self.assertEqual(
            [
                (event["record"], event["id"], event["label"], event["exit_code"])
                for event in comparison["matched_events"]
            ],
            [
                ("a4", ids["a4"], A4_PROBE_LABELS[1], 0),
                ("a1", ids["a1"], A1_PROBE_LABEL, 0),
                ("a8", ids["a8"], A8_PROBE_LABEL, 0),
                ("a4-first", ids["a4-first"], A4_PROBE_LABELS[0], 3),
            ],
        )
        self.assertEqual(comparison["matched_events"][0]["start_utc"], precise(at(64, 0.017)))
        ledger = observed(comparison, LEDGER)
        self.assertEqual(ledger["a4_event"], ids["a4"])
        self.assertEqual([row["chain_length"] for row in ledger["a1_and_a8_events"]], [1, 2])
        gaps = [row["gap_seconds"] for row in observed(comparison, TIME)["a1_and_a8_events"]]
        self.assertAlmostEqual(gaps[0], 29.522, places=6)
        self.assertAlmostEqual(gaps[1], 91.666, places=6)
        cpu = observed(comparison, CPU)
        self.assertEqual(
            [(row["record"], row["list"], row["service"]) for row in cpu["descriptions"]],
            [
                ("a4", "service_descriptions", DESK),
                ("a4", "service_descriptions", GATE),
                ("a1", "service_descriptions", DESK),
                ("a1", "service_descriptions", GATE),
                ("a1", "service_descriptions_after", DESK),
                ("a1", "service_descriptions_after", GATE),
                ("a8", "service_descriptions", DESK),
                ("a8", "service_descriptions", GATE),
                ("a4-first", "service_descriptions", DESK),
                ("a4-first", "service_descriptions", GATE),
            ],
        )
        self.assertEqual(cpu["missing_lists"], [])
        report = comparison["a4_first_run"]
        self.assertEqual((report["gated"], report["id"]), (False, ids["a4-first"]))
        self.assertTrue(report["precedes_every_a1_and_a8_event"])
        self.assertEqual([row["chain_length"] for row in report["in_the_ledger"]], [3, 4])

    def test_without_a4_first_the_first_record_is_neither_read_nor_reported(self) -> None:
        status, comparison, errors = evaluate(Scenario())
        self.assertEqual(status, 0, errors)
        self.assertIsNone(written(comparison)["a4_first_run"])
        self.assertEqual([item["role"] for item in written(comparison)["inputs"]["records"]], ["a4", "a1", "a8"])

    def test_the_first_a4_run_is_reported_and_not_gated(self) -> None:
        scenario = Scenario()
        scenario.chain("redeploy", "deploy")
        scenario.run("a4-first", A4_PROBE_LABELS[0], at(91, 0.5), at(92, 0.9), ["teardown"], exit_code=3)
        scenario.record("a4-first", "A-4", at(91, 1), at(92), passed=False)
        status, comparison, errors = evaluate(scenario, first=True)
        self.assertEqual(status, 0, errors)
        report = written(comparison)["a4_first_run"]
        self.assertFalse(report["gated"])
        self.assertFalse(report["precedes_every_a1_and_a8_event"])
        self.assertTrue(written(comparison)["passed"])


class OrderTests(unittest.TestCase):
    def test_an_a1_event_chained_before_the_a4_event_fails_the_ledger_condition(self) -> None:
        scenario = Scenario()
        scenario.chain("a1", "redeploy")
        scenario.chain("a4", "a1")
        status, comparison, errors = evaluate(scenario)
        self.assertEqual(status, 3, errors)
        self.assertEqual(verdicts(comparison), all_but(LEDGER))
        rows = observed(comparison, LEDGER)["a1_and_a8_events"]
        self.assertEqual(
            [(row["label"], row["a4_event_is_ancestor"], row["chain_length"]) for row in rows],
            [(A1_PROBE_LABEL, False, None), (A8_PROBE_LABEL, False, None)],
        )

    def test_the_a4_event_reached_only_through_the_second_parent_of_a_merge_event_passes(self) -> None:
        # A-1 is a merge event: its first parent is a note on a side branch from the deploy, which never
        # reaches the A-4 event; only its second parent is the A-4 event.
        scenario = Scenario()
        scenario.note("side", at(84, 40), ["deploy"])
        scenario.chain("a1", "side", "a4")
        status, comparison, errors = evaluate(scenario)
        self.assertEqual(status, 0, errors)
        rows = observed(comparison, LEDGER)["a1_and_a8_events"]
        self.assertEqual(
            [(row["label"], row["a4_event_is_ancestor"], row["chain_length"]) for row in rows],
            [(A1_PROBE_LABEL, True, 1), (A8_PROBE_LABEL, True, 2)],
        )

    def test_a_cycle_of_previous_links_ends_and_fails_the_ledger_condition(self) -> None:
        # Each case: the notes it adds, each naming no event at first, then the previous links it sets.
        cases: dict[str, tuple[tuple[str, ...], tuple[tuple[str, str], ...]]] = {
            "A-1 and A-8 name each other": ((), (("a1", "a8"), ("a8", "a1"))),
            "A-1 and A-8 each name itself": ((), (("a1", "a1"), ("a8", "a8"))),
            # The cycle lies behind the start of both walks and holds neither A-1 nor A-8 (A-8 still
            # names A-1), so a walk ends only if it records every event it visits, not only its start.
            "A-1 enters a cycle of two notes": (("n1", "n2"), (("n1", "n2"), ("n2", "n1"), ("a1", "n1"))),
        }
        for label, (notes, links) in cases.items():
            with self.subTest(case=label):
                scenario = Scenario()
                for offset, name in enumerate(notes):
                    scenario.note(name, at(84, 40 + offset), [])
                for name, parent in links:
                    scenario.chain(name, parent)
                with counted_lookups() as counted:
                    status, comparison, errors = evaluate(scenario)
                self.assertEqual(status, 3, errors)
                self.assertEqual(verdicts(comparison), all_but(LEDGER))
                rows = observed(comparison, LEDGER)["a1_and_a8_events"]
                self.assertEqual(
                    [(row["a4_event_is_ancestor"], row["chain_length"]) for row in rows], [(False, None)] * 2
                )
                # Two walks, one from A-1 and one from A-8, each looking every event up at most once.
                self.assertLessEqual(counted[0].lookups, 2 * len(scenario.events))

    def test_an_a4_id_that_sorts_after_fails_the_ledger_condition_although_chained_first(self) -> None:
        scenario = Scenario()
        scenario.rename("a4", "20300102T130000000000Z-run-00000000ff")  # synthetic, later than every other id
        status, comparison, errors = evaluate(scenario)
        self.assertEqual(status, 3, errors)
        self.assertEqual(verdicts(comparison), all_but(LEDGER))
        rows = observed(comparison, LEDGER)["a1_and_a8_events"]
        self.assertTrue(all(row["a4_event_is_ancestor"] and not row["a4_id_sorts_before"] for row in rows))

    def test_overlapping_or_touching_runs_fail_the_time_condition(self) -> None:
        # A-1 starts one second before the A-4 run ended, or at the very moment it ended (strict order).
        for start, gap in ((at(84, 26.522), -1.0), (at(84, 27.522), 0.0)):
            with self.subTest(gap=gap):
                scenario = Scenario()
                scenario.start("a1", start)
                status, comparison, errors = evaluate(scenario)
                self.assertEqual(status, 3, errors)
                self.assertEqual(verdicts(comparison), all_but(TIME))
                rows = observed(comparison, TIME)["a1_and_a8_events"]
                self.assertEqual(
                    [(row["label"], row["passed"]) for row in rows], [(A1_PROBE_LABEL, False), (A8_PROBE_LABEL, True)]
                )
                self.assertAlmostEqual(rows[0]["gap_seconds"], gap, places=6)


class MatchingTests(unittest.TestCase):
    def test_near_miss_labels_are_ignored(self) -> None:
        # Each near miss runs in the very window of the run it imitates, chained after the teardown: if
        # it took part, the imitated run's record would match two run events and the check would stop.
        for label, imitated in (
            ("m1-a1-probe-2", "a1"),
            ("m1-a1-probe ", "a1"),  # a trailing space
            ("M1-A1-PROBE", "a1"),
            ("m1-a4-probe-3", "a4"),
        ):
            with self.subTest(label=label):
                scenario = Scenario()
                scenario.run("near-miss", label, *scenario.window(imitated), ["teardown"])
                status, comparison, errors = evaluate(scenario)
                self.assertEqual(status, 0, errors)
                ids = {name: event["id"] for name, event in scenario.events.items()}
                self.assertEqual(
                    [event["id"] for event in written(comparison)["matched_events"]], [ids["a4"], ids["a1"], ids["a8"]]
                )
                self.assertEqual(
                    [row["id"] for row in observed(comparison, LEDGER)["a1_and_a8_events"]], [ids["a1"], ids["a8"]]
                )

    def test_the_window_includes_both_ends_at_exactly_two_seconds(self) -> None:
        # The A-8 record starts at at(86) and finishes at at(87, 9), whole seconds. The A-8 run event is
        # moved so that one end of its widened window falls exactly on the record, or one microsecond
        # inside it, which leaves the record 2.000001 s beyond that end.
        cases = (
            ("start exactly 2 s before the run started", at(86, 2), at(87, 9.5), 0),
            ("finish exactly 2 s after the run ended", at(85, 59.5), at(87, 7), 0),
            ("start 2.000001 s before the run started", at(86, 2.000001), at(87, 9.5), 1),
            ("finish 2.000001 s after the run ended", at(85, 59.5), at(87, 6.999999), 1),
        )
        for label, start, end, expected in cases:
            with self.subTest(case=label):
                scenario = Scenario()
                scenario.run("a8", A8_PROBE_LABEL, start, end, ["a1"])
                scenario.chain("teardown", "a8")
                scenario.records["a8"]["started_at_utc"] = whole(at(86))
                self.assertEqual(scenario.records["a8"]["finished_at_utc"], whole(at(87, 9)))
                status, comparison, errors = evaluate(scenario)
                self.assertEqual(status, expected, errors)
                if expected == 0:
                    matched = {event["record"]: event["id"] for event in written(comparison)["matched_events"]}
                    self.assertEqual(matched["a8"], scenario.events["a8"]["id"])
                else:
                    self.assertIsNone(comparison)
                    self.assertIn("the a8 record planning/evidence/m1-a8-result.json must match exactly one", errors)
                    self.assertIn("it matches 0 (none)", errors)


class ServiceTests(unittest.TestCase):
    def test_a_differing_service_name_fails_the_service_condition(self) -> None:
        cases: list[tuple[str, str, str, list[Any]]] = [
            ("A-8 names another service", "a8", "services", [DESK, OTHER]),
            ("A-1 names three services", "a1", "services", [DESK, GATE, OTHER]),
            ("A-4 names one service twice", "a4", "services", [DESK, DESK]),
            ("A-4 describes one service twice", "a4", "service_descriptions", [description(DESK, 2)] * 2),
            ("A-1 describes another service after", "a1", "service_descriptions_after", [description(OTHER, 1)]),
        ]
        for label, role, field, value in cases:
            with self.subTest(case=label):
                scenario = Scenario()
                scenario.records[role][field] = value
                status, comparison, errors = evaluate(scenario)
                self.assertEqual(status, 3, errors)
                self.assertEqual(verdicts(comparison), all_but(SERVICES))
                failed = [row["record"] for row in observed(comparison, SERVICES)["records"] if not row["passed"]]
                self.assertIn(role, failed)


class CpuTests(unittest.TestCase):
    def test_false_missing_or_another_cpu_throttling_value_fails_the_cpu_condition(self) -> None:
        cases: list[tuple[str, str, str, int, str | bool | None]] = [
            ("false after the forced revision", "a1", "service_descriptions_after", 1, "false"),
            ("missing in A-8", "a8", "service_descriptions", 0, None),
            ("a JSON true instead of the string", "a4", "service_descriptions", 1, True),
        ]
        for label, role, field, index, value in cases:
            with self.subTest(case=label):
                scenario = Scenario()
                entry = scenario.records[role][field][index]
                if value is None:
                    del entry["cpu_throttling"]
                else:
                    entry["cpu_throttling"] = value
                status, comparison, errors = evaluate(scenario)
                self.assertEqual(status, 3, errors)
                self.assertEqual(verdicts(comparison), all_but(CPU))
                rows = observed(comparison, CPU)["descriptions"]
                self.assertEqual([(row["record"], row["list"]) for row in rows if not row["passed"]], [(role, field)])

    def test_the_first_a4_record_is_checked_when_given(self) -> None:
        scenario = Scenario()
        scenario.records["a4-first"]["service_descriptions"][0]["cpu_throttling"] = "false"
        status, _, errors = evaluate(scenario)
        self.assertEqual(status, 0, errors)
        status, comparison, errors = evaluate(scenario, first=True)
        self.assertEqual(status, 3, errors)
        self.assertEqual(verdicts(comparison), all_but(CPU))

    def test_a_missing_description_list_fails_and_never_passes_on_nothing(self) -> None:
        scenario = Scenario()
        del scenario.records["a1"]["service_descriptions_after"]
        status, comparison, errors = evaluate(scenario)
        self.assertEqual(status, 3, errors)
        self.assertFalse(verdicts(comparison)[CPU])
        self.assertEqual(
            observed(comparison, CPU)["missing_lists"], [{"record": "a1", "list": "service_descriptions_after"}]
        )


class InputTests(unittest.TestCase):
    """Inputs that cannot decide the check: exit status 1, and nothing is written."""

    def assert_refused(self, scenario: Scenario, expected: str, *, first: bool = False) -> None:
        status, comparison, errors = evaluate(scenario, first=first)
        self.assertEqual(status, 1, errors)
        self.assertIsNone(comparison)
        self.assertIn(expected, errors)

    def test_a_record_that_matches_no_run_event_is_refused(self) -> None:
        scenario = Scenario()
        scenario.records["a8"]["finished_at_utc"] = whole(at(87, 12))  # 2.837 s after the A-8 run ended
        self.assert_refused(scenario, "the a8 record planning/evidence/m1-a8-result.json must match exactly one")

    def test_a_record_within_two_seconds_of_its_run_event_matches(self) -> None:
        scenario = Scenario()
        scenario.records["a8"]["finished_at_utc"] = whole(at(87, 11))  # 1.837 s after the A-8 run ended
        status, _, errors = evaluate(scenario)
        self.assertEqual(status, 0, errors)

    def test_a_record_that_matches_two_run_events_is_refused(self) -> None:
        scenario = Scenario()
        scenario.run("a1-again", A1_PROBE_LABEL, at(84, 57.5), at(85, 38.2), ["a1"])
        self.assert_refused(scenario, "it matches 2")

    def test_the_two_a4_records_must_match_different_run_events(self) -> None:
        scenario = Scenario()
        scenario.records["a4-first"] = dict(scenario.records["a4"])
        self.assert_refused(scenario, "the a4 and a4-first records match the same run event", first=True)

    def test_a_record_of_another_spike_is_refused(self) -> None:
        scenario = Scenario()
        scenario.records["a1"]["spike"] = "A-8"
        self.assert_refused(scenario, "holds spike 'A-8', not A-1")

    def test_swapped_a4_records_are_refused(self) -> None:
        # The first A-4 record (its gate failed, its run exited with 3) as --a4, the passing one as --a4-first.
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            paths = Scenario().write(base)
            swapped = {**paths, "a4": paths["a4-first"], "a4-first": paths["a4"]}
            out = base / "t-dep-02.json"
            status, errors = run_check(base, swapped, out, first=True)
            self.assertEqual(status, 1, errors)
            self.assertIn(
                "the a4 record planning/evidence/m1-a4-first-result.json is not the passing A-4 record", errors
            )
            self.assertFalse(out.exists())

    def test_an_a4_record_whose_gate_did_not_pass_is_refused(self) -> None:
        cases: list[tuple[str, dict[str, Any] | None, str]] = [
            ("the gate failed", {"passed": False, "conditions": []}, "False"),
            ("the string true", {"passed": "true", "conditions": []}, "'true'"),
            ("no passed field", {"conditions": []}, "None"),
            ("no gate", None, "None"),
        ]
        for label, gate, shown in cases:
            with self.subTest(case=label):
                scenario = Scenario()
                if gate is None:
                    del scenario.records["a4"]["gate"]
                else:
                    scenario.records["a4"]["gate"] = gate
                self.assert_refused(
                    scenario,
                    "the a4 record planning/evidence/m1-a4-result.json is not the passing A-4 record: its "
                    f"gate.passed is {shown}, not true",
                )

    def test_an_a4_record_whose_run_event_did_not_exit_with_status_0_is_refused(self) -> None:
        for exit_code in (3, None):
            with self.subTest(exit_code=exit_code):
                scenario = Scenario()
                run = scenario.events["a4"]["run"]
                if exit_code is None:
                    del run["exit_code"]
                else:
                    run["exit_code"] = exit_code
                self.assert_refused(
                    scenario,
                    "the a4 record planning/evidence/m1-a4-result.json is not the passing A-4 record: the run "
                    f"event {scenario.events['a4']['id']} matched to it has the exit_code {exit_code!r}, not 0",
                )

    def test_a_missing_predecessor_is_refused(self) -> None:
        scenario = Scenario()
        missing = "20300102T112500000000Z-note-00000000ee"  # synthetic: no event file holds this id
        scenario.events["a8"]["previous"] = [missing]
        self.assert_refused(
            scenario,
            f"the event {scenario.events['a8']['id']} names the predecessor {missing}, which the ledger lacks",
        )

    def test_an_unreadable_or_renamed_event_is_refused(self) -> None:
        for change, expected in (("truncate", "is not JSON"), ("rename", "which is not its file name")):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary).resolve()
                paths = Scenario().write(base)
                event = sorted(paths["events"].glob("*.json"))[0]
                if change == "truncate":
                    event.write_text("{", encoding="ascii")
                else:
                    event.rename(event.with_name("20300102T095959000000Z-note-00000000aa.json"))
                status, errors = run_check(base, paths, base / "t-dep-02.json")
                self.assertEqual(status, 1, errors)
                self.assertIn(expected, errors)
                self.assertFalse((base / "t-dep-02.json").exists())

    def test_an_input_outside_the_assignment_directory_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            paths = Scenario().write(base / "elsewhere")
            (base / "assignment").mkdir()
            status, errors = run_check(base / "assignment", paths, base / "assignment" / "t-dep-02.json")
            self.assertEqual(status, 1, errors)
            self.assertIn("is not inside the assignment directory", errors)


class OutputTests(unittest.TestCase):
    def test_an_existing_out_file_is_refused_and_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            paths = Scenario().write(base)
            out = base / "t-dep-02.json"
            out.write_text("kept\n", encoding="ascii")
            with self.assertRaises(SystemExit) as raised:
                run_check(base, paths, out)
            self.assertEqual(raised.exception.code, 2)
            self.assertEqual(out.read_text(encoding="ascii"), "kept\n")

    def test_the_same_recorded_at_gives_byte_identical_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            paths = Scenario().write(base)
            one, two, three = base / "one.json", base / "two.json", base / "three.json"
            for out in (one, two):
                status, errors = run_check(base, paths, out, first=True)
                self.assertEqual(status, 0, errors)
            status, errors = run_check(base, paths, three, first=True, recorded_at="2030-01-02T12:00:01Z")
            self.assertEqual(status, 0, errors)
            self.assertEqual(one.read_bytes(), two.read_bytes())
            self.assertNotEqual(one.read_bytes(), three.read_bytes())

    def test_a_recorded_at_that_is_not_a_utc_timestamp_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            paths = Scenario().write(base)
            with self.assertRaises(SystemExit) as raised:
                run_check(base, paths, base / "t-dep-02.json", recorded_at="yesterday")
            self.assertEqual(raised.exception.code, 2)
            self.assertFalse((base / "t-dep-02.json").exists())


if __name__ == "__main__":
    unittest.main()
