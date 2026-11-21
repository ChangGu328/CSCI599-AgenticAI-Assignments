"""Check T-DEP-02: spike A-4 ran before spikes A-1 and A-8, and both ran on its two services with CPU
allocated only during requests.

The check reads every ledger event under planning/events and the result files that the A-4, A-1 and
A-8 probes wrote, and writes the comparison to the new JSON file named by --out. Each record is
matched to the one run event of its spike whose window holds the record's start and finish. Only a
run event whose label equals one of the probe labels exactly takes part. A run event ends at its
recorded_at_utc and starts duration_seconds earlier; the records keep whole seconds, so the window
is widened by MATCH_TOLERANCE_SECONDS on each side, both ends included. The --a4 record must be the
passing A-4 record: its gate.passed is true and the run event matched to it exited with status 0.
The four conditions:

- the run event of the passing A-4 record is an ancestor of every A-1 and A-8 run event in the
  ledger, by the chain of previous links (every parent of a merge event is followed), and its id
  sorts before theirs;
- that A-4 run ended before every A-1 and A-8 run started;
- the A-1 and A-8 records name exactly the two services of the A-4 record, and the service
  descriptions of each record name exactly its services;
- every captured service description has cpu_throttling "true" (CPU only during requests, no
  always-on CPU): those of A-4, of A-1 before and after its forced revision, of A-8, and of the
  first A-4 record when --a4-first names it.

With --a4-first the comparison also reports, without gating on it, whether the first A-4 run
preceded the A-1 and A-8 runs. The file lists every input with its path relative to the assignment
directory and its SHA-256, and names this module with its digest; with the same inputs and the same
--recorded-at a second run writes the same bytes. The check reads local files only: no gcloud, no
network.

Exit status:

- 0: every condition passed;
- 3: a condition failed;
- 1: an input could not be read or does not decide the check (a record that matches no run event or
  more than one, an --a4 record that is not the passing A-4 record, a walk of previous links that
  meets an id the ledger lacks), and nothing is written; a failed write of the comparison (a value
  shaped like a credential, refused before anything is written, or an operating-system error) also
  exits with 1;
- 2: a usage error, which argparse reports (a missing option, an --out file that exists, a
  --recorded-at that is not a UTC timestamp), and nothing is written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .evidence import ASSIGNMENT_DIR, CredentialShapeError, Redactor, utc_now, write_result
from .evidence import SCHEMA as RECORD_SCHEMA

CHECK_ID = "T-DEP-02"
SCHEMA = "a4-spike-order/1"

# The labels under which the coordinator ran the probes through `workflow.py run`. Spike A-4 ran
# twice: the first probe, which failed its gate, and the rerun after the redeploy.
A4_PROBE_LABELS = ("m1-a4-probe", "m1-a4-probe-2")
A1_PROBE_LABEL = "m1-a1-probe"
A8_PROBE_LABEL = "m1-a8-probe"
LABELS_BY_SPIKE: dict[str, tuple[str, ...]] = {
    "A-4": A4_PROBE_LABELS,
    "A-1": (A1_PROBE_LABEL,),
    "A-8": (A8_PROBE_LABEL,),
}
PROBE_LABELS = frozenset(label for labels in LABELS_BY_SPIKE.values() for label in labels)
# The ledger keeps microseconds and the records whole seconds, so a record belongs to a run event
# when its start and finish lie inside the event's window widened by this many seconds.
MATCH_TOLERANCE_SECONDS = 2
# The value of the run.googleapis.com/cpu-throttling annotation, as the probes keep it, that means
# CPU allocated only during requests (the default); "false" is the always-on CPU setting.
CPU_ONLY_DURING_REQUESTS = "true"
# The records by command-line option: the spike each must hold, and the description lists each must
# hold (A-1 also describes the services after its forced new revision).
SPIKE_BY_ROLE = {"a4": "A-4", "a1": "A-1", "a8": "A-8", "a4-first": "A-4"}
DESCRIPTION_LISTS: dict[str, tuple[str, ...]] = {
    "a4": ("service_descriptions",),
    "a1": ("service_descriptions", "service_descriptions_after"),
    "a8": ("service_descriptions",),
    "a4-first": ("service_descriptions",),
}
# The timestamps of the ledger (microseconds) and of the records (whole seconds), both in UTC.
_UTC_FORMATS = ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ")


class InputError(ValueError):
    """An input could not be read or does not decide the check (a record that matches no run event or
    more than one, an --a4 record that is not the passing A-4 record): nothing is written and the
    exit status is 1."""


@dataclass(frozen=True)
class Condition:
    """One condition of the check, with what was observed (the shape of the probes' gate conditions)."""

    name: str
    description: str
    passed: bool
    observed: Any = None


@dataclass(frozen=True)
class Event:
    """One ledger event: its id, which is also its file name, its kind and the ids it chains to."""

    event_id: str
    kind: str
    previous: tuple[str, ...]


@dataclass(frozen=True)
class RunEvent:
    """A run event under one of the probe labels. It ended at its recorded_at_utc and started
    duration_seconds earlier."""

    event_id: str
    label: str
    start: datetime
    end: datetime
    duration_seconds: float
    exit_code: int | None

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.event_id,
            "label": self.label,
            "start_utc": stamp(self.start),
            "end_utc": stamp(self.end),
            "duration_seconds": self.duration_seconds,
            "exit_code": self.exit_code,
        }


@dataclass(frozen=True)
class Ledger:
    """The ledger directory: the path and digest of each event file, every event by id, and the run
    events under the probe labels, sorted by id."""

    directory: str
    files: list[dict[str, str]]
    events: dict[str, Event]
    runs: list[RunEvent]

    def runs_under(self, labels: Sequence[str]) -> list[RunEvent]:
        return [run for run in self.runs if run.label in labels]


@dataclass(frozen=True)
class SpikeRecord:
    """A probe's result file, read for one role (its command-line option), with its digest."""

    role: str
    path: str
    sha256: str
    data: Mapping[str, Any]
    started: datetime
    finished: datetime

    def summary(self) -> dict[str, Any]:
        gate = self.data.get("gate")
        return {
            "role": self.role,
            "path": self.path,
            "sha256": self.sha256,
            "spike": self.data.get("spike"),
            "started_at_utc": self.data.get("started_at_utc"),
            "finished_at_utc": self.data.get("finished_at_utc"),
            "record_complete": self.data.get("complete"),
            "record_gate_passed": gate.get("passed") if isinstance(gate, Mapping) else None,
        }


def stamp(moment: datetime) -> str:
    """A moment in the ledger's form, with microseconds."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_utc(value: Any, what: str) -> datetime:
    """A UTC timestamp as the ledger (microseconds) or a record (whole seconds) writes it."""
    if isinstance(value, str):
        for form in _UTC_FORMATS:
            try:
                return datetime.strptime(value, form).replace(tzinfo=UTC)
            except ValueError:
                continue
    raise InputError(f"{what} is not a UTC timestamp such as 2026-11-21T05:42:08Z: {value!r}")


def relative(path: Path, assignment_dir: Path) -> str:
    """The path relative to the assignment directory, with forward slashes, as the output names it."""
    try:
        return path.resolve().relative_to(assignment_dir.resolve()).as_posix()
    except ValueError as error:
        raise InputError(f"{path} is not inside the assignment directory, so the output cannot name it") from error


def read_json(path: Path, shown: str) -> tuple[Any, str]:
    """The parsed content of a JSON file and the SHA-256 of the very bytes that were parsed."""
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise InputError(f"{shown} could not be read: {type(error).__name__}") from error
    try:
        data = json.loads(raw)
    except ValueError as error:  # also bytes that are not UTF-8 text
        raise InputError(f"{shown} is not JSON: {error}") from error
    return data, hashlib.sha256(raw).hexdigest()


def _seconds(value: Any) -> float | None:
    """A finite, non-negative number of seconds as a float, or None when the value is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        seconds = float(value)
    except OverflowError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _event(data: Any, stem: str, shown: str) -> Event:
    """The event that a ledger file holds; its id must be its file name."""
    if not isinstance(data, Mapping):
        raise InputError(f"{shown} does not hold a JSON object")
    if data.get("id") != stem:
        raise InputError(f"{shown} holds the id {data.get('id')!r}, which is not its file name")
    kind, previous = data.get("kind"), data.get("previous")
    if not isinstance(kind, str):
        raise InputError(f"{shown} names no kind")
    if not isinstance(previous, list) or not all(isinstance(item, str) for item in previous):
        raise InputError(f"{shown} has no list of previous event ids")
    return Event(stem, kind, tuple(previous))


def _probe_run(data: Mapping[str, Any], event: Event, shown: str) -> RunEvent | None:
    """The run event under a probe label that the file holds, or None for any other event."""
    if event.kind != "run":
        return None
    run = data.get("run")
    if not isinstance(run, Mapping) or not isinstance(run.get("label"), str):
        raise InputError(f"{shown} is a run event without a label")
    label = str(run["label"])
    if label not in PROBE_LABELS:
        return None
    seconds = _seconds(run.get("duration_seconds"))
    if seconds is None:
        raise InputError(f"{shown} has no finite, non-negative duration_seconds")
    end = parse_utc(data.get("recorded_at_utc"), f"recorded_at_utc of {shown}")
    try:
        start = end - timedelta(seconds=seconds)
    except OverflowError as error:
        raise InputError(f"duration_seconds of {shown} is out of range") from error
    exit_code = run.get("exit_code")
    known_exit = isinstance(exit_code, int) and not isinstance(exit_code, bool)
    return RunEvent(event.event_id, label, start, end, seconds, exit_code if known_exit else None)


def load_ledger(directory: Path, assignment_dir: Path) -> Ledger:
    """Every event file of the ledger directory with its digest, every event by id, and the run
    events under the probe labels."""
    shown = relative(directory, assignment_dir)
    if not directory.is_dir():
        raise InputError(f"the ledger directory {shown} does not exist")
    files: list[dict[str, str]] = []
    events: dict[str, Event] = {}
    runs: list[RunEvent] = []
    for path in sorted(directory.glob("*.json")):
        name = relative(path, assignment_dir)
        data, digest = read_json(path, name)
        event = _event(data, path.stem, name)
        files.append({"path": name, "sha256": digest})
        events[event.event_id] = event
        run = _probe_run(data, event, name)
        if run is not None:
            runs.append(run)
    if not events:
        raise InputError(f"the ledger directory {shown} holds no event file")
    return Ledger(shown, files, events, sorted(runs, key=lambda run: run.event_id))


def load_record(role: str, path: Path, assignment_dir: Path) -> SpikeRecord:
    """A probe's result file for one role: a spike result of the role's spike, with its start and finish."""
    shown = relative(path, assignment_dir)
    data, digest = read_json(path, shown)
    if not isinstance(data, Mapping) or data.get("schema") != RECORD_SCHEMA:
        raise InputError(f"the {role} record {shown} is not a spike result ({RECORD_SCHEMA})")
    spike = SPIKE_BY_ROLE[role]
    if data.get("spike") != spike:
        raise InputError(f"the {role} record {shown} holds spike {data.get('spike')!r}, not {spike}")
    started = parse_utc(data.get("started_at_utc"), f"started_at_utc of {shown}")
    finished = parse_utc(data.get("finished_at_utc"), f"finished_at_utc of {shown}")
    return SpikeRecord(role, shown, digest, data, started, finished)


def _holds(run: RunEvent, record: SpikeRecord) -> bool:
    """Whether the run's window, widened by MATCH_TOLERANCE_SECONDS on each side, holds both the
    record's start and its finish."""
    slack = timedelta(seconds=MATCH_TOLERANCE_SECONDS)
    low, high = run.start - slack, run.end + slack
    return low <= record.started <= high and low <= record.finished <= high


def match_event(record: SpikeRecord, ledger: Ledger) -> RunEvent:
    """The one run event of the record's spike whose window holds the record."""
    labels = LABELS_BY_SPIKE[SPIKE_BY_ROLE[record.role]]
    matches = [run for run in ledger.runs_under(labels) if _holds(run, record)]
    if len(matches) != 1:
        found = ", ".join(run.event_id for run in matches) or "none"
        raise InputError(
            f"the {record.role} record {record.path} must match exactly one run event labelled "
            f"{' or '.join(labels)}; it matches {len(matches)} ({found})"
        )
    return matches[0]


def require_passing_a4(record: SpikeRecord, run: RunEvent) -> None:
    """Refuses an --a4 record that is not the passing A-4 record: its gate.passed must be true (a JSON
    true) and the run event matched to it must have exited with status 0. The first A-4 record given
    as --a4, for example, would otherwise be compared as if it were the passing one."""
    gate = record.data.get("gate")
    passed = gate.get("passed") if isinstance(gate, Mapping) else None
    if passed is not True:
        raise InputError(
            f"the {record.role} record {record.path} is not the passing A-4 record: its gate.passed is "
            f"{passed!r}, not true"
        )
    if run.exit_code != 0:
        raise InputError(
            f"the {record.role} record {record.path} is not the passing A-4 record: the run event "
            f"{run.event_id} matched to it has the exit_code {run.exit_code!r}, not 0"
        )


def chain_length(events: Mapping[str, Event], start: str, ancestor: str) -> int | None:
    """The number of previous links on the shortest chain from the event `start` back to `ancestor`,
    or None when `ancestor` cannot be reached from it."""
    seen = {start}
    frontier = deque([(start, 0)])
    while frontier:
        current, length = frontier.popleft()
        for parent in events[current].previous:
            if parent == ancestor:
                return length + 1
            if parent not in events:
                raise InputError(f"the event {current} names the predecessor {parent}, which the ledger lacks")
            if parent not in seen:
                seen.add(parent)
                frontier.append((parent, length + 1))
    return None


def ledger_order(ledger: Ledger, first: RunEvent, later: Sequence[RunEvent]) -> list[dict[str, Any]]:
    """For each later run event: whether `first` is reached from it by previous links, in how many,
    and whether the id of `first` sorts before its id."""
    rows: list[dict[str, Any]] = []
    for run in later:
        length = chain_length(ledger.events, run.event_id, first.event_id)
        sorts_before = first.event_id < run.event_id
        rows.append(
            {
                "id": run.event_id,
                "label": run.label,
                "a4_event_is_ancestor": length is not None,
                "chain_length": length,
                "a4_id_sorts_before": sorts_before,
                "passed": length is not None and sorts_before,
            }
        )
    return rows


def time_order(first: RunEvent, later: Sequence[RunEvent]) -> list[dict[str, Any]]:
    """For each later run event: its start, the seconds from the end of `first` to that start, and
    whether `first` ended strictly before it."""
    return [
        {
            "id": run.event_id,
            "label": run.label,
            "start_utc": stamp(run.start),
            "gap_seconds": round((run.start - first.end).total_seconds(), 6),
            "passed": first.end < run.start,
        }
        for run in later
    ]


def _all_passed(rows: Sequence[Mapping[str, Any]]) -> bool:
    return bool(rows) and all(row["passed"] is True for row in rows)


def order_conditions(ledger: Ledger, a4_run: RunEvent, later: Sequence[RunEvent]) -> list[Condition]:
    """Conditions a and b: the passing A-4 run before every A-1 and A-8 run, in the ledger and in time."""
    in_ledger = ledger_order(ledger, a4_run, later)
    in_time = time_order(a4_run, later)
    return [
        Condition(
            "a4-event-precedes-a1-and-a8-in-the-ledger",
            "The run event of the passing A-4 record is an ancestor of every A-1 and A-8 run event in the "
            "ledger, by the chain of previous links, and its id sorts before theirs.",
            _all_passed(in_ledger),
            {"a4_event": a4_run.event_id, "a1_and_a8_events": in_ledger},
        ),
        Condition(
            "a4-run-ended-before-a1-and-a8-started",
            "The A-4 run ended (its recorded_at_utc) strictly before every A-1 and A-8 run started (their "
            "recorded_at_utc minus duration_seconds).",
            _all_passed(in_time),
            {"a4_event": a4_run.event_id, "a4_end_utc": stamp(a4_run.end), "a1_and_a8_events": in_time},
        ),
    ]


def _names(value: Any) -> list[str] | None:
    """The value when it is a list of strings, else None."""
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return [str(item) for item in value]
    return None


def _two_distinct(names: list[str] | None) -> bool:
    return names is not None and len(names) == 2 and len(set(names)) == 2


def _described_names(descriptions: Any) -> list[Any] | None:
    """The name field of each description, or None when the value is not a non-empty list of objects."""
    if isinstance(descriptions, list) and descriptions and all(isinstance(item, Mapping) for item in descriptions):
        return [item.get("name") for item in descriptions]
    return None


def _describe_exactly(names: list[str] | None, described: Mapping[str, list[Any] | None]) -> bool:
    """Whether every description list names each of the services exactly once, and nothing else."""
    if names is None:
        return False
    for listed in described.values():
        if listed is None or not all(isinstance(name, str) for name in listed) or sorted(listed) != sorted(names):
            return False
    return True


def same_services(a4: SpikeRecord, others: Sequence[SpikeRecord]) -> Condition:
    """Condition c: the A-1 and A-8 records name exactly the two services of the A-4 record, and the
    description lists of every record name exactly the record's services."""
    expected = _names(a4.data.get("services"))
    rows: list[dict[str, Any]] = []
    for record in (a4, *others):
        names = _names(record.data.get("services"))
        described = {field: _described_names(record.data.get(field)) for field in DESCRIPTION_LISTS[record.role]}
        two = _two_distinct(names)
        same = (
            names is not None
            and expected is not None
            and two
            and _two_distinct(expected)
            and set(names) == set(expected)
        )
        exact = _describe_exactly(names, described)
        rows.append(
            {
                "record": record.role,
                "services": record.data.get("services"),
                "two_distinct_names": two,
                "same_set_as_a4": same,
                "description_names": described,
                "descriptions_match_services": exact,
                "passed": two and same and exact,
            }
        )
    return Condition(
        "same-two-services",
        "The A-1 and A-8 records name exactly the two service names of the A-4 record, and the service "
        "descriptions of each record name exactly its services.",
        _all_passed(rows),
        {"a4_services": a4.data.get("services"), "records": rows},
    )


def _cpu_row(role: str, field: str, item: Any) -> dict[str, Any]:
    """What one captured description says about the CPU allocation of its service."""
    description: Mapping[str, Any] = item if isinstance(item, Mapping) else {}
    throttling = description.get("cpu_throttling")
    return {
        "record": role,
        "list": field,
        "service": description.get("name"),
        "cpu_throttling": throttling,
        "min_scale": description.get("min_scale"),
        "latest_ready_revision": description.get("latest_ready_revision"),
        "passed": throttling == CPU_ONLY_DURING_REQUESTS,
    }


def cpu_condition(records: Sequence[SpikeRecord]) -> Condition:
    """Condition d: cpu_throttling "true" in every captured service description of the records; a
    missing or empty description list fails it, so that it never passes on no description."""
    rows: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []
    for record in records:
        for field in DESCRIPTION_LISTS[record.role]:
            descriptions = record.data.get(field)
            if not isinstance(descriptions, list) or not descriptions:
                missing.append({"record": record.role, "list": field})
                continue
            for item in descriptions:
                rows.append(_cpu_row(record.role, field, item))
    return Condition(
        "cpu-only-during-requests",
        "Every captured service description of the A-4, A-1 (before and after its forced revision) and A-8 "
        'records, and of the first A-4 record when given, has cpu_throttling "true": CPU allocated only '
        "during requests, with no always-on CPU setting.",
        not missing and _all_passed(rows),
        {"required_cpu_throttling": CPU_ONLY_DURING_REQUESTS, "descriptions": rows, "missing_lists": missing},
    )


def first_run_report(ledger: Ledger, first_run: RunEvent, later: Sequence[RunEvent]) -> dict[str, Any]:
    """Whether the first A-4 run preceded every A-1 and A-8 run, in the ledger and in time: reported,
    not gated."""
    in_ledger = ledger_order(ledger, first_run, later)
    in_time = time_order(first_run, later)
    return {
        "gated": False,
        "id": first_run.event_id,
        "label": first_run.label,
        "in_the_ledger": in_ledger,
        "in_time": in_time,
        "precedes_every_a1_and_a8_event": _all_passed(in_ledger) and _all_passed(in_time),
    }


def script_digest() -> dict[str, str]:
    """This module's path relative to the assignment directory and its SHA-256."""
    here = Path(__file__).resolve()
    return {
        "path": here.relative_to(ASSIGNMENT_DIR).as_posix(),
        "sha256": hashlib.sha256(here.read_bytes()).hexdigest(),
    }


def compare(events_dir: Path, paths: Mapping[str, Path], assignment_dir: Path, recorded_at: str) -> dict[str, Any]:
    """The comparison of check T-DEP-02, from the ledger directory and the records by role."""
    ledger = load_ledger(events_dir, assignment_dir)
    records = {role: load_record(role, path, assignment_dir) for role, path in paths.items()}
    matched = {role: match_event(record, ledger) for role, record in records.items()}
    require_passing_a4(records["a4"], matched["a4"])
    first = matched.get("a4-first")
    if first is not None and first.event_id == matched["a4"].event_id:
        raise InputError(f"the a4 and a4-first records match the same run event {first.event_id}")
    later = ledger.runs_under((A1_PROBE_LABEL, A8_PROBE_LABEL))
    conditions = [
        *order_conditions(ledger, matched["a4"], later),
        same_services(records["a4"], [records["a1"], records["a8"]]),
        cpu_condition(list(records.values())),
    ]
    return {
        "schema": SCHEMA,
        "check_id": CHECK_ID,
        "recorded_at_utc": recorded_at,
        "script": script_digest(),
        "inputs": {
            "events": {"directory": ledger.directory, "files": ledger.files},
            "records": [record.summary() for record in records.values()],
        },
        "matching": {
            "labels": {spike: list(labels) for spike, labels in LABELS_BY_SPIKE.items()},
            "event_window": "from recorded_at_utc minus duration_seconds to recorded_at_utc",
            "tolerance_seconds": MATCH_TOLERANCE_SECONDS,
        },
        "matched_events": [{"record": role, **run.summary()} for role, run in matched.items()],
        "conditions": [asdict(condition) for condition in conditions],
        "passed": all(condition.passed for condition in conditions),
        "a4_first_run": None if first is None else first_run_report(ledger, first, later),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Check T-DEP-02: compare the ledger's run events with the A-4, A-1 and A-8 records. "
        "Run from the assignment directory; reads local files only."
    )
    parser.add_argument(
        "--events-dir", type=Path, default=Path("planning/events"), help="the ledger events (default: planning/events)"
    )
    parser.add_argument(
        "--a4",
        type=Path,
        required=True,
        help="the record of the passing A-4 run: its gate passed and its run event exited with status 0",
    )
    parser.add_argument("--a4-first", type=Path, help="the record of the first A-4 run: reported and its CPU checked")
    parser.add_argument("--a1", type=Path, required=True, help="the record of the A-1 run")
    parser.add_argument("--a8", type=Path, required=True, help="the record of the A-8 run")
    parser.add_argument("--out", type=Path, required=True, help="new JSON file for the comparison")
    parser.add_argument(
        "--recorded-at", help="UTC time written as recorded_at_utc (default: now), so that a rerun repeats the bytes"
    )
    return parser


def main(argv: Sequence[str] | None = None, *, assignment_dir: Path = ASSIGNMENT_DIR) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("the comparison file exists; give a new path")
    recorded_at = utc_now() if args.recorded_at is None else str(args.recorded_at)
    try:
        parse_utc(recorded_at, "--recorded-at")
    except InputError as error:
        parser.error(str(error))
    paths: dict[str, Path] = {"a4": args.a4, "a1": args.a1, "a8": args.a8}
    if args.a4_first is not None:
        paths["a4-first"] = args.a4_first
    try:
        comparison = compare(args.events_dir, paths, assignment_dir, recorded_at)
    except InputError as error:
        print(f"input error: {error}", file=sys.stderr)
        return 1
    try:
        write_result(args.out, comparison, Redactor({}))
    except (CredentialShapeError, OSError) as error:
        print(f"not written: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    for condition in comparison["conditions"]:
        print(f"{'PASS' if condition['passed'] else 'FAIL'} {condition['name']}")
    report = comparison["a4_first_run"]
    if report is not None:
        verdict = "yes" if report["precedes_every_a1_and_a8_event"] else "no"
        print(f"INFO the first A-4 run preceded every A-1 and A-8 run: {verdict} (reported, not gated)")
    return 0 if comparison["passed"] else 3
